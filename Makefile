# -*- mode: makefile-gmake; coding: utf-8 -*-
DESTDIR ?=
PREFIX ?= /usr

all:

install:
	install -vd $(DESTDIR)$(PREFIX)/bin
	install -v -m 755 xot.py $(DESTDIR)$(PREFIX)/bin/xot
	install -vd $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps
	install -v -m 644 data/xot.svg $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/
	install -vd $(DESTDIR)$(PREFIX)/share/applications
	install -v -m 644 data/xot.desktop $(DESTDIR)$(PREFIX)/share/applications/
	install -vd $(DESTDIR)/etc/xdg/autostart
	install -v -m 644 data/xot.desktop $(DESTDIR)/etc/xdg/autostart/

clean:
	$(RM) -r __pycache__
