#ifndef BUTTONS_H
#define BUTTONS_H

typedef struct {
    const char  name[64];
    int         id;
} Button;

#define BUTTONS_COUNT 6

#ifdef BUTTONS_IMPLEMENTATION
Button buttons[BUTTONS_COUNT] = {
  { .name = "LMB",          .id = 0 },
  { .name = "RMB",          .id = 1 },
  { .name = "Wheel",        .id = 2 },
  { .name = "MOUSE4",       .id = 4 },
  { .name = "MOUSE5",       .id = 3 },
  { .name = "MiddleButton", .id = 5 },
};
#else
extern Button buttons[BUTTONS_COUNT];
#endif

#endif
