## Rules that apply to every program

- Language: C++20, standard library only. No platform headers (no `<windows.h>`), no third-party code, no threads.
- It must compile with Microsoft's compiler (`cl /std:c++20 /EHsc /GR /W3`) with no errors. Write portable code; avoid compiler extensions except where this specification asks for one.
- Layout: one flat folder of 3 to 7 source files: at least 2 `.cpp` files plus headers (`.h`). No subfolders. Exactly one `main`, taking no arguments. The program reads no input, no files, no environment, and exits with code 0.
- Size: roughly 400 to 1000 lines in total. Organise it as you would a small real project: meaningful types and functions, no single giant function.
- Output: every line that starts with `RESULT ` must be exactly as this specification says (spacing, case, order). Other output lines are allowed and free in form, but keep them few.
- Integer arithmetic only unless the specification says otherwise. "Integer division" means C++ integer division (truncates toward zero). Hex output is lowercase without `0x`, zero-padded to the stated width.
- FNV-1a 32-bit hash, where used: start with 2166136261; for each byte: `h ^= byte; h *= 16777619` (mod 2^32).
- Comments: normal, brief. Do not mention this specification, its section numbers, or that the code was generated.
