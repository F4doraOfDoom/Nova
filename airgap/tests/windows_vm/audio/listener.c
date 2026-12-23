#include <gio/gio.h>
#include <glib-unix.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
static char *pcm;
static gsize len, pos;
static FILE *capture;
static GDBusNodeInfo *info;
static GDBusConnection *control;
static GError *err;
static guint64 readbytes, writebytes;
static void check(void) {
  if (err) {
    fprintf(stderr, "%s\n", err->message);
    exit(1);
  }
}
#include "control.h"
static char *microphone(gsize n) {
  char *data = g_malloc0(n);
  if (mic_ready && client && n) {
    if (!pos)
      notice(client, "started\n");
    gsize count = MIN(n, len - pos);
    /* Sample before handing over the block containing the final audible
     * sample. Never interpolate a later timestamp within that block. */
    if (pos < edge_bytes && edge_bytes <= pos + count)
      edge_us = monotonic_us();
    memcpy(data, pcm + pos, count);
    pos += count;
    if (pos == len)
      finish("finished\n");
  } else if (mic_ready && !client && n) {
    echo_read(data, n);
  }
  if (!readbytes)
    fprintf(stderr, "First mic read %zu\n", n);
  readbytes += n;
  return data;
}

static void speaker(const char *data, gsize n) {
  if (n % 4)
    exit(2); /* A partial stereo frame is not usable evidence. */
  /* Start collecting the response only after the armed WAV's audible
   * edge. A reply during its trailing silence can wait in the ring. */
  gboolean tee = echo_active() && echo.linked && (!client || edge_us);
  for (gsize i = 0; i < n; i += 4) {
    gint left = (gint16)u16(data + i);
    gint right = (gint16)u16(data + i + 2);
    if (audible(left, right))
      ++voiced;
    if (tee)
      echo_push(left, right);
  }
  if (capture && (fwrite(data, 1, n, capture) != n || fflush(capture))) {
    perror("capture");
    fclose(capture);
    capture = NULL;
  }
  if (!writebytes)
    fprintf(stderr, "First speaker write %zu\n", n);
  writebytes += n;
}

/* Track actual QEMU capture activation independently of Init, Read and
 * the Nova process lifetime. One stream closing cannot hide another. */
static void activation(const char *path, const char *method, GVariant *params) {
  if (!g_str_has_suffix(path, "AudioInListener"))
    return;
  guint64 id;
  gboolean enabled = FALSE;
  if (!strcmp(method, "SetEnabled"))
    g_variant_get(params, "(tb)", &id, &enabled);
  else if (!strcmp(method, "Fini"))
    g_variant_get(params, "(t)", &id);
  else
    return;
  if (enabled) {
    if (!enabled_mics)
      enabled_mics =
          g_hash_table_new_full(g_int64_hash, g_int64_equal, g_free, NULL);
    guint64 *key = g_new(guint64, 1);
    *key = id;
    g_hash_table_add(enabled_mics, key);
  } else if (enabled_mics) {
    g_hash_table_remove(enabled_mics, &id);
  }
}

static void handle(GDBusConnection *c, const char *sender, const char *path,
                   const char *iface, const char *m, GVariant *params,
                   GDBusMethodInvocation *inv, gpointer d) {
  GVariant *reply = NULL;
  if (!strcmp(m, "Read")) {
    guint64 n;
    g_variant_get_child(params, 1, "t", &n);
    if (n > 16777216)
      exit(2);
    char *data = microphone(n);
    reply = g_variant_new("(@ay)",
                          g_variant_new_from_data(G_VARIANT_TYPE("ay"), data, n,
                                                  TRUE, g_free, data));
  } else if (!strcmp(m, "Write")) {
    GVariant *v = g_variant_get_child_value(params, 1);
    gsize n;
    const void *data = g_variant_get_fixed_array(v, &n, 1);
    speaker(data, n);
    g_variant_unref(v);
  } else {
    if (!strcmp(m, "Init")) {
      guint64 id;
      guint8 bits, ch;
      gboolean sign, fp, be;
      guint32 freq, frame, rate;
      g_variant_get(params, "(tybbuyuub)", &id, &bits, &sign, &fp, &freq, &ch,
                    &frame, &rate, &be);
      if (bits != 16 || !sign || fp || be || freq != 48000 || ch != 2 ||
          frame != 4 || rate != 192000) {
        fprintf(stderr, "Unexpected audio format\n");
        exit(2);
      }
      if (strstr(path, "InListener"))
        mic_ready = TRUE;
    }
    activation(path, m, params);
    char *s = g_variant_print(params, TRUE);
    fprintf(stderr,
            "%s %s %s [mic=%" G_GUINT64_FORMAT " spk=%" G_GUINT64_FORMAT "]\n",
            path, m, s, readbytes, writebytes);
    g_free(s);
  }
  g_dbus_method_invocation_return_value(inv, reply);
}
static GVariant *getprop(GDBusConnection *conn, const char *sender,
                         const char *path, const char *iface, const char *prop,
                         GError **error, gpointer user) {
  return g_variant_new_strv(NULL, 0);
}
static GDBusInterfaceVTable table = {.method_call = handle,
                                     .get_property = getprop};
static void closed(GDBusConnection *c, gboolean vanished, GError *error,
                   gpointer user) {
  fprintf(stderr, "Disconnected\n");
  exit(0);
}
static GDBusConnection *connectfd(int fd) {
  GSocket *s = g_socket_new_from_fd(fd, &err);
  check();
  GSocketConnection *conn = g_socket_connection_factory_create_connection(s);
  GDBusConnection *db = g_dbus_connection_new_sync(
      G_IO_STREAM(conn), NULL,
      G_DBUS_CONNECTION_FLAGS_AUTHENTICATION_CLIENT |
          G_DBUS_CONNECTION_FLAGS_DELAY_MESSAGE_PROCESSING,
      NULL, NULL, &err);
  check();
  g_signal_connect(db, "closed", G_CALLBACK(closed), NULL);
  return db;
}
static gboolean reg(gpointer dir) {
  char *name = dir;
  int f[2];
  if (socketpair(AF_UNIX, SOCK_STREAM, 0, f))
    exit(2);
  GUnixFDList *fds = g_unix_fd_list_new_from_array(f, 1);
  char *meth = g_strdup_printf("Register%sListener", name);
  GVariant *r = g_dbus_connection_call_with_unix_fd_list_sync(
      control, NULL, "/org/qemu/Display1/Audio", "org.qemu.Display1.Audio",
      meth, g_variant_new("(h)", 0), NULL, 0, 10000, fds, NULL, NULL, &err);
  check();
  g_variant_unref(r);
  g_object_unref(fds);
  GDBusConnection *conn = connectfd(f[1]);
  char *path = g_strdup_printf("/org/qemu/Display1/Audio%sListener", name);
  char *iface = g_strdup_printf("org.qemu.Display1.Audio%sListener", name);
  g_dbus_connection_register_object(
      conn, path, g_dbus_node_info_lookup_interface(info, iface), &table, NULL,
      NULL, &err);
  check();
  g_dbus_connection_start_message_processing(conn);
  fprintf(stderr, "Registered %s\n", name);
  if (!strcmp(name, "In"))
    g_timeout_add(100, reg, "Out");
  return FALSE;
}
static gboolean shutdown_listener(gpointer unused) { exit(0); }
static void setup(const char *root, const char *output, const char *path) {
  umask(077);
  signal(SIGPIPE, SIG_IGN);
  if (!basename_ok(path) || strlen(path) > 103 ||
      (strcmp(output, "-") && !basename_ok(output)))
    exit(2);
  input_dir = open_root(root);
  if (input_dir < 0) {
    fprintf(stderr, "Invalid input directory\n");
    exit(2);
  }
  g_unix_signal_add(SIGTERM, shutdown_listener, NULL);
  g_unix_signal_add(SIGINT, shutdown_listener, NULL);
  listen_local(path);
  if (strcmp(output, "-")) {
    int fd = open(output, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0600);
    if (fd < 0 || !(capture = fdopen(fd, "wb"))) {
      perror("capture");
      exit(1);
    }
  }
}

int main(int argc, char **argv) {
  if (argc != 6 && argc != 7)
    return 2;
  if (argc == 7) {
    if (!g_uuid_string_is_valid(argv[6]) ||
        !strcmp(argv[6], "00000000-0000-0000-0000-000000000000") ||
        strspn(argv[6], "0123456789abcdef-") != 36)
      return 2;
    peer_uuid = argv[6];
  }
  char *xml;
  g_file_get_contents(argv[2], &xml, NULL, &err);
  check();
  info = g_dbus_node_info_new_for_xml(xml, &err);
  check();
  setup(argv[3], argv[4], argv[5]);
  control = connectfd(atoi(argv[1]));
  g_dbus_connection_start_message_processing(control);
  g_timeout_add(100, reg, "In");
  g_main_loop_run(g_main_loop_new(NULL, FALSE));
  return 0;
}
