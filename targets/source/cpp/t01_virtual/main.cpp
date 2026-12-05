// t01_virtual: virtual methods with single, multiple, template and virtual inheritance.
#include <cstdio>
#include "lab.h"

using namespace lab;

int main(int argc, char** argv) {
    (void)argv;
    Shape* shapes[8];
    int n = 0;
    for (int i = 0; i < 8; ++i)
        shapes[n++] = make_shape((i + argc) % 7, 1.5 + i, 2.0 + argc);
    char buf[128];
    for (int i = 0; i < n; ++i) {
        describe(*shapes[i], buf, sizeof buf);
        std::printf("%s\n", buf);
        if (auto* s = dynamic_cast<Serializable*>(shapes[i])) {
            char out[64];
            std::printf("  serialized %d bytes, version %d\n", s->serialize(out, sizeof out), s->version());
        }
        if (auto* d = dynamic_cast<Drawable*>(shapes[i])) {
            d->draw();
            std::printf("  layer %d\n", d->layer());
        }
        if (auto* r = dynamic_cast<Rect*>(shapes[i]))
            std::printf("  diagonal %.3f\n", r->diagonal());
    }
    std::printf("total area %.3f\n", total_area(shapes, n));
    for (int i = 0; i < 4; ++i) {
        Node* nd = make_node((i + argc) % 4);
        std::printf("node kind %d\n", nd->kind());
        if (auto* l = dynamic_cast<LeftNode*>(nd)) std::printf("  left %d\n", l->left());
        if (auto* r = dynamic_cast<RightNode*>(nd)) std::printf("  right %d\n", r->right());
        delete nd;
    }
    for (int i = 0; i < n; ++i) delete shapes[i];
    return 0;
}
