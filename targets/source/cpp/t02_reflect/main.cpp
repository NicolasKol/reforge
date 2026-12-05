// t02_reflect: a reflection-style registry that records field names with offsets and accessors.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    touch_registrations();
    char buf[2048];
    dump_fields(buf, sizeof buf);
    std::printf("%s", buf);
    Actor a{};
    a._hp = 40 + argc;
    a._level = 3;
    const FieldDesc* f = TypeRegistry::find("Actor", "_hp");
    if (f) {
        f->set(&a, f->get(&a) * 2);
        std::printf("Actor._hp at +%u = %d\n", f->offset, a._hp);
    }
    Wagon w{};
    f = TypeRegistry::find("Wagon", argc > 1 ? "_cargo" : "_wheels");
    if (f) {
        f->set(&w, 4);
        std::printf("Wagon.%s at +%u = %d\n", f->name, f->offset, f->get(&w));
    }
    std::printf("%d fields\n", TypeRegistry::count());
    return 0;
}
