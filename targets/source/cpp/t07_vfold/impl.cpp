#include "lab.h"

namespace lab {

#define LAB_U_DEF(N)        \
    static U##N g_u##N;     \
    U##N* get_u##N() { return &g_u##N; }
LAB_U_LIST(LAB_U_DEF)

#define LAB_C_CASE(N) case N: return new C##N;
#define LAB_W_CASE(N) case 16 + N: return new W##N;

Component* make_component(int which) {
    switch (which) {
        LAB_C_LIST(LAB_C_CASE)
        LAB_W_LIST(LAB_W_CASE)
        default: return new Widget;
    }
}

int component_count() { return 16 + 8 + 1; }

}  // namespace lab
