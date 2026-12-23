#include <errno.h>
#include <fcntl.h>
#include <gio/gunixsocketaddress.h>
#include <glib/gstdio.h>
#include <signal.h>
#include <sys/stat.h>
#include <time.h>

static GSocket *client;
static gboolean mic_ready;
static GHashTable *enabled_mics;
static int input_dir;
static const char *peer_uuid;
/* The GLib main context serializes requests and both listener callbacks. */
static char clip_sha[65] =
    "0000000000000000000000000000000000000000000000000000000000000000";
static gsize edge_bytes;
static guint64 edge_us, voiced;

static guint16 u16(const char *p) {
  guint16 v;
  memcpy(&v, p, 2);
  return GUINT16_FROM_LE(v);
}
static guint32 u32(const char *p) {
  guint32 v;
  memcpy(&v, p, 4);
  return GUINT32_FROM_LE(v);
}

/* The operator supplies an input root. Pin every directory by descriptor.
 * Commands can name a single regular fixture directly below that root. */
static int open_root(const char *path) {
  if (!*path)
    return -1;
  const int flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW;
  int dir = open(*path == '/' ? "/" : ".", flags);
  g_auto(GStrv) parts = g_strsplit(path, "/", -1);
  for (char **part = parts; dir >= 0 && *part; part++) {
    if (!**part || !strcmp(*part, "."))
      continue;
    int child = !strcmp(*part, "..") ? -1 : openat(dir, *part, flags);
    close(dir);
    dir = child;
  }
  return dir;
}

static gboolean basename_ok(const char *name) {
  return g_ascii_isalnum(*name) && strlen(name) <= 128 && !strstr(name, "..") &&
         strspn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123"
                      "456789_.-") == strlen(name);
}

/* End of the last audible millisecond in original 16 kHz mono PCM,
 * including a partial final bin. Convert its position, never the signal,
 * to the 48 kHz stereo byte offset consumed by QEMU. */
static gsize last_edge(const char *samples, gsize frames) {
  const double floor_power = 33954.69782823648; /* 32768^2 * 10^(-45/10) */
  for (gsize end = frames; end;) {
    gsize start = ((end - 1) / 16) * 16;
    guint64 energy = 0;
    for (gsize i = start; i < end; ++i) {
      gint sample = (gint16)u16(samples + 2 * i);
      energy += sample * sample;
    }
    if (energy > (end - start) * floor_power)
      return end * 3 * 4;
    end = start;
  }
  return 0;
}

static guint64 monotonic_us(void) {
  struct timespec now;
  if (clock_gettime(CLOCK_MONOTONIC, &now))
    return 0;
  return (guint64)now.tv_sec * 1000000 + now.tv_nsec / 1000;
}

#include "echo.h"

static gboolean load_clip(char *request) {
  const char *name = request;
  char *space = strchr(request, ' ');
  if (space) {
    if (space - request != 64 || strspn(request, "0123456789abcdef") != 64)
      return FALSE;
    *space = 0;
    name = space + 1;
  }
  if (!basename_ok(name) || !g_str_has_suffix(name, ".wav"))
    return FALSE;
  struct stat before;
  if (fstatat(input_dir, name, &before, AT_SYMLINK_NOFOLLOW) ||
      !S_ISREG(before.st_mode))
    return FALSE;
  int fd = openat(input_dir, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0)
    return FALSE;
  struct stat st;
  if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 ||
      st.st_dev != before.st_dev || st.st_ino != before.st_ino ||
      st.st_size < 44 || st.st_size > 8 * 1024 * 1024) {
    close(fd);
    return FALSE;
  }
  gsize size = st.st_size;
  g_autofree char *buf = g_malloc(size);
  for (gsize off = 0; off < size;) {
    ssize_t r = read(fd, buf + off, size - off);
    if (r < 0 && errno == EINTR)
      continue;
    if (r <= 0) {
      close(fd);
      return FALSE;
    }
    off += r;
  }

  gboolean stable =
      !fstat(fd, &st) && st.st_size == (off_t)size && st.st_nlink == 1;
  close(fd);
  /* Deliberately accept only the canonical PCM layout used by vm_audio.
   * Reject extra chunks, clipped frames, inconsistent rates and padding. */
  if (!stable || memcmp(buf, "RIFF", 4) || u32(buf + 4) != size - 8 ||
      memcmp(buf + 8, "WAVEfmt ", 8) || u32(buf + 16) != 16 ||
      u16(buf + 20) != 1 || u16(buf + 34) != 16 || memcmp(buf + 36, "data", 4))
    return FALSE;
  guint ch = u16(buf + 22), freq = u32(buf + 24);
  gsize n = u32(buf + 40);
  if ((ch != 1 && ch != 2) || (freq != 16000 && freq != 48000) ||
      u32(buf + 28) != freq * ch * 2 || u16(buf + 32) != ch * 2 || !n ||
      n != size - 44 || n % (2 * ch))
    return FALSE;
  /* Hash exactly the immutable snapshot we convert, including its header.
   * Do not reopen the name or touch playback state on a failed pin. */
  g_autofree char *actual =
      g_compute_checksum_for_data(G_CHECKSUM_SHA256, (const guchar *)buf, size);
  if (!actual || (space && strcmp(actual, request)))
    return FALSE;
  guint scale = 48000 / freq;
  const char *p = buf + 44;
  len = n * 2 / ch * scale;
  pos = 0;
  pcm = g_malloc(len);
  const gsize frames = n / (2 * ch);
  for (gsize i = 0; i < frames; i++) {
    for (guint c = 0; c < 2; c++) {
      const guint src = c % ch;
      gint a = (gint16)u16(p + 2 * (i * ch + src));
      gint b = (gint16)u16(p + 2 * (MIN(i + 1, frames - 1) * ch + src));
      for (guint j = 0; j < scale; j++) {
        gint16 v = GINT16_TO_LE(a + (b - a) * (int)j / (int)scale);
        memcpy(pcm + 4 * (i * scale + j) + 2 * c, &v, 2);
      }
    }
  }
  memcpy(clip_sha, actual, sizeof clip_sha);
  edge_bytes = (ch == 1 && freq == 16000) ? last_edge(p, frames) : 0;
  edge_us = 0;
  return TRUE;
}
/* Only three small notices per connection. Never block QEMU on a slow reader.
 */
static void notice(GSocket *s, const char *text) {
  g_socket_set_blocking(s, FALSE);
  g_socket_send(s, text, strlen(text), NULL, NULL);
}
static void finish(const char *msg) {
  notice(client, msg);
  g_clear_object(&client);
  g_clear_pointer(&pcm, g_free);
  len = pos = 0;
}
typedef struct {
  GSocket *socket;
  char line[256];
  gsize used;
} Request;
static void free_request(gpointer p) {
  Request *r = p;
  g_object_unref(r->socket);
  g_free(r);
}
static gboolean command(GSocket *s, GIOCondition cond, gpointer data) {
  Request *r = data;
  ssize_t n = g_socket_receive(s, r->line + r->used, sizeof(r->line) - r->used,
                               NULL, NULL);
  if (n <= 0)
    return FALSE;
  r->used += n;
  char *end = memchr(r->line, '\n', r->used);
  if (!end && r->used < sizeof(r->line))
    return TRUE;
  if (!end || end != r->line + r->used - 1 || memchr(r->line, 0, r->used)) {
    notice(s, "error invalid line\n");
    return FALSE;
  }
  *end = 0;
  if (!strcmp(r->line, "!peer")) {
    if (peer_uuid) {
      char reply[48];
      g_snprintf(reply, sizeof reply, "uuid=%s\n", peer_uuid);
      notice(s, reply);
    } else {
      notice(s, "error no peer UUID\n");
    }
  } else if (!strcmp(r->line, "!active")) {
    notice(s, enabled_mics && g_hash_table_size(enabled_mics)
                  ? "active mic=1\n"
                  : "active mic=0\n");
  } else if (!strcmp(r->line, "!evidence")) {
    char summary[160];
    g_snprintf(summary, sizeof summary,
               "evidence sha256=%s edge_us=%" G_GUINT64_FORMAT
               " voiced=%" G_GUINT64_FORMAT "\n",
               clip_sha, edge_us, voiced);
    notice(s, summary);
  } else if (!strcmp(r->line, "!echo-on")) {
    notice(s, echo_on() ? "echo on\n" : "error cannot arm echo\n");
  } else if (!strcmp(r->line, "!echo-off")) {
    echo_off();
    notice(s, "echo off\n");
  } else if (!strcmp(r->line, "!echo-status")) {
    char summary[128];
    g_snprintf(summary, sizeof summary,
               "echo active=%d sent=%" G_GUINT64_FORMAT
               " dropped=%" G_GUINT64_FORMAT "\n",
               echo_active(), echo_sent, echo_dropped);
    notice(s, summary);
  } else if (!strcmp(r->line, "!cancel")) {
    echo_off();
    edge_us = 0;
    if (client)
      finish("cancelled\n");
    notice(s, "idle\n");
  } else if (!strcmp(r->line, "!status")) {
    char status[180];
    g_snprintf(status, sizeof status,
               "%s pos=%zu total=%zu mic=%" G_GUINT64_FORMAT
               " speaker=%" G_GUINT64_FORMAT "\n",
               client ? "busy" : "idle", pos, len, readbytes, writebytes);
    notice(s, status);
  } else if (client)
    notice(s, "busy\n");
  else if (!load_clip(r->line)) {
    echo_off();
    edge_us = 0;
    notice(s, "error invalid WAV or SHA-256\n");
  } else {
    echo_link();
    client = g_object_ref(s);
    notice(s, "queued\n");
  }
  return FALSE;
}
static gboolean incoming(GSocketService *service, GSocketConnection *conn,
                         GObject *source, gpointer data) {
  Request *r = g_new0(Request, 1);
  r->socket = g_object_ref(g_socket_connection_get_socket(conn));
  g_socket_set_blocking(r->socket, FALSE);
  g_socket_set_timeout(r->socket, 5);
  GSource *src = g_socket_create_source(r->socket, G_IO_IN | G_IO_HUP, NULL);
  g_source_set_callback(src, G_SOURCE_FUNC(command), r, free_request);
  g_source_attach(src, NULL);
  g_source_unref(src);
  return TRUE;
}
static const char *socket_path;
static struct stat owned;
static void cleanup_socket(void) {
  struct stat now;
  if (socket_path && !lstat(socket_path, &now) && S_ISSOCK(now.st_mode) &&
      owned.st_dev == now.st_dev && owned.st_ino == now.st_ino)
    unlink(socket_path);
}
static void listen_local(const char *path) {
  GSocketService *service = g_socket_service_new();
  GSocketAddress *a = g_unix_socket_address_new(path);
  if (strcmp(g_unix_socket_address_get_path(G_UNIX_SOCKET_ADDRESS(a)), path))
    exit(2);
  g_socket_listener_add_address(G_SOCKET_LISTENER(service), a,
                                G_SOCKET_TYPE_STREAM, G_SOCKET_PROTOCOL_DEFAULT,
                                NULL, NULL, &err);
  check();
  if (lstat(path, &owned) || !S_ISSOCK(owned.st_mode))
    exit(2);
  socket_path = path;
  atexit(cleanup_socket);
  g_signal_connect(service, "incoming", G_CALLBACK(incoming), NULL);
  g_socket_service_start(service);
}
