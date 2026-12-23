/* Private, one-command negative test. Only the GLib main context touches
 * this ring. Counts persist across arms, but the audio never does. */
enum {
  ECHO_DELAY = 4800,     /* 100 ms in 48 kHz frames */
  ECHO_CAPACITY = 24000, /* delay plus 400 ms of callback skew */
  ECHO_LIMIT = 480000,   /* at most 10 virtual seconds, including gaps */
};
static struct {
  guint64 deadline;
  gboolean linked;
  guint head, tail;
  gint16 pcm[ECHO_CAPACITY][2];
} echo;
static guint64 echo_sent, echo_dropped;

static void echo_off(void) {
  if (echo.deadline)
    memset(&echo, 0, sizeof echo);
}

static gboolean echo_active(void) {
  if (!echo.deadline)
    return FALSE;
  guint64 now = monotonic_us();
  if (!now || now >= echo.deadline)
    echo_off();
  return echo.deadline != 0;
}

/* Idempotent while armed. A second on request cannot extend the limit. */
static gboolean echo_on(void) {
  if (echo_active())
    return TRUE;
  guint64 now = monotonic_us();
  if (!now || client)
    return FALSE;
  echo.deadline = now + 240 * G_USEC_PER_SEC;
  return TRUE;
}

static void echo_link(void) {
  if (!echo_active())
    return;
  if (echo.linked)
    echo_off(); /* A new command can never inherit an earlier response. */
  else
    echo.linked = TRUE;
}

static gboolean audible(gint left, gint right) {
  /* 32768 * 10^(-45/20) = 184.268... */
  return ABS(left) > 184 || ABS(right) > 184;
}

/* Schedule the current OutListener frame against the mic consumption
 * clock. Zeros in cleared slots supply silence on producer underrun.
 * An overrun drops frames instead of replacing unconsumed samples. */
static void echo_push(gint left, gint right) {
  if (!echo.tail && !audible(left, right))
    return;
  echo.tail = MAX(echo.tail, echo.head + ECHO_DELAY);
  if (echo.tail >= ECHO_LIMIT)
    return;
  if (echo.tail - echo.head >= ECHO_CAPACITY) {
    ++echo_dropped;
    return;
  }
  gint16 *slot = echo.pcm[echo.tail++ % ECHO_CAPACITY];
  slot[0] = left / 2;
  slot[1] = right / 2;
}

/* The caller invokes this only for a whole silent Read after the WAV
 * finished. Never substitute inside a command, including its quiet tail. */
static void echo_read(char *data, gsize n) {
  if (!echo_active() || !echo.tail)
    return;
  if (n % 4)
    exit(2);
  for (gsize i = 0; i < n; i += 4) {
    gint16 *slot = echo.pcm[echo.head++ % ECHO_CAPACITY];
    if (audible(slot[0], slot[1]))
      ++echo_sent;
    gint16 out[2] = {GINT16_TO_LE(slot[0]), GINT16_TO_LE(slot[1])};
    memcpy(data + i, out, sizeof out);
    slot[0] = slot[1] = 0;
    if (echo.head == ECHO_LIMIT) {
      echo_off();
      return;
    }
  }
}
