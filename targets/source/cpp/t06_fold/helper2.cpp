#include "lab.h"

namespace lab {

// a second function called `helper`; the first lives in impl.cpp
static int helper(int x) { return x * 17 - 3; }
int main_helper_result(int x) { return helper(x) - helper(x - 1); }

}  // namespace lab
