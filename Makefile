CC ?= cc
CFLAGS ?= -Wall -O2
PKG_CONFIG ?= pkg-config
LIBUSB_CFLAGS := $(shell $(PKG_CONFIG) --cflags libusb-1.0)
LIBUSB_LIBS := $(shell $(PKG_CONFIG) --libs libusb-1.0)

SOURCES := main.c xenta.c
HEADERS := buttons.h keys.h xenta.h

m800pro-drv: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) $(LIBUSB_CFLAGS) $(SOURCES) -o $@ $(LIBUSB_LIBS)

.PHONY: clean
clean:
	rm -f m800pro-drv
