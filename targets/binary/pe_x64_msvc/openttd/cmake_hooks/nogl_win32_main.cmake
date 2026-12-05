# Included after project() via CMAKE_PROJECT_INCLUDE (build_openttd.py, config Pnogl1).
# Deviation for the MSVC 14.44 internal compiler error (C1001 in c2.dll during link-time code generation,
# attributed to src/os/windows/win32_main.cpp): compile that one translation unit without /GL, so it
# enters the link as ordinary machine code.  Every other object keeps /GL.  OpenTTD's source is not changed.
set_source_files_properties("${CMAKE_SOURCE_DIR}/src/os/windows/win32_main.cpp" PROPERTIES COMPILE_OPTIONS "/GL-")
message(STATUS "pilot hook: win32_main.cpp compiled with /GL-")
