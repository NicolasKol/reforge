#pragma once
#include <cstdint>

namespace lab {

struct Msg {
    uint32_t id;
    int a;
    int b;
};

// ---- flavour 1: a table of free functions --------------------------------
typedef int (*HandlerFn)(const Msg&);

struct HandlerEntry {
    uint32_t id;
    const char* name;
    HandlerFn fn;
};

int dispatch(const Msg& m);
int handler_count();

// ---- flavour 2: one handler class per message -----------------------------
struct Troc {
    virtual ~Troc();
    virtual uint32_t id() const = 0;
    virtual int handle(const Msg& m) = 0;
};

int dispatch_troc(const Msg& m);
int troc_count();

}  // namespace lab
