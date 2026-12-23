/* Standalone socket harness. No VM or D-Bus connection is needed. */
#define main listener_main
#include "listener.c"
#undef main

/* Only this test binary has a simulated device. Its private stdin pipe
 * carries a little-endian read length or zero followed by a stereo frame.
 * A one-byte acknowledgement brackets the real callback with host clocks. */
static gboolean simulate(gint fd, GIOCondition condition, gpointer unused) {
  static char packet[8];
  static gsize used;
  ssize_t n = read(fd, packet + used, sizeof packet - used);
  if (n < 0 && errno == EINTR)
    return TRUE;
  if (n <= 0)
    exit(used || n < 0 ? 2 : 0);
  used += n;
  if (used < sizeof packet)
    return TRUE;
  used = 0;
  guint32 bytes = u32(packet);
  char response[5] = {'K'};
  ssize_t length = 1;
  if (bytes == G_MAXUINT32) {
    /* Return a single observed input frame to the test driver. */
    g_autofree char *sample = microphone(4);
    memcpy(response + 1, sample, 4);
    length += 4;
  } else if (bytes == G_MAXUINT32 - 1) {
    /* Exercise the real deadline check without waiting a minute. */
    if (echo.deadline)
      echo.deadline = 1;
  } else if (bytes == G_MAXUINT32 - 2) {
    /* Simulate a QEMU input/output activation or finalization. */
    guint16 action = u16(packet + 4);
    guint64 id = ((guint64)1 << 48) + u16(packet + 6);
    const char *path = action & 4 ? "/org/qemu/Display1/AudioOutListener"
                                  : "/org/qemu/Display1/AudioInListener";
    gboolean fini = action & 2;
    GVariant *params =
        fini ? g_variant_new("(t)", id) : g_variant_new("(tb)", id, action & 1);
    activation(path, fini ? "Fini" : "SetEnabled", params);
    g_variant_unref(params);
  } else if (bytes & 0x80000000u) {
    guint32 count = bytes & 0x7fffffffu;
    if (!count || count > 480000)
      exit(2);
    g_autofree char *burst = g_malloc(count * 4);
    for (guint32 i = 0; i < count; ++i)
      memcpy(burst + 4 * i, packet + 4, 4);
    speaker(burst, count * 4);
  } else if (bytes > 16777216) {
    exit(2);
  } else if (bytes) {
    g_free(microphone(bytes));
  } else {
    speaker(packet + 4, 4);
  }
  if (write(STDOUT_FILENO, response, length) != length)
    exit(2);
  return TRUE;
}

int main(int argc, char **argv) {
  if (argc != 4 && !(argc == 5 && !strcmp(argv[4], "--simulate")))
    return 2;
  setup(argv[1], argv[2], argv[3]);
  if (argc == 5) {
    mic_ready = TRUE;
    g_unix_fd_add(STDIN_FILENO, G_IO_IN | G_IO_HUP, simulate, NULL);
  }
  g_main_loop_run(g_main_loop_new(NULL, FALSE));
  return 0;
}
