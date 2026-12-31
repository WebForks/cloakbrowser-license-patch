CXX ?= g++
CXXFLAGS ?= -std=c++17 -Wall -Wextra -Werror -pedantic -O2 -pthread
LDFLAGS ?= -pthread

SRCS := \
	../switches.cc \
	../prng.cc \
	../persona_tables.cc \
	../fingerprint_config.cc \
	cloakbrowser_core_test.cc

TARGET := cloakbrowser_core_test

.PHONY: all test clean

all: $(TARGET)

$(TARGET): $(SRCS) ../switches.h ../prng.h ../persona_tables.h ../fingerprint_config.h
	$(CXX) $(CXXFLAGS) -I.. $(SRCS) -o $(TARGET) $(LDFLAGS)

test: $(TARGET)
	./$(TARGET)

clean:
	rm -f $(TARGET)
