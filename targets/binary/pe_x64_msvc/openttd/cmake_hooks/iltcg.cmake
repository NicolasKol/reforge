# Included after project() via CMAKE_PROJECT_INCLUDE (build_openttd.py, config Piltcg).
# CMake's MSVC IPO link options are "/INCREMENTAL:NO /LTCG", appended after every user flag; replace the
# plain /LTCG with incremental LTCG so the linker writes its .iobj/.ipdb state (and, presumably, the ILTCG
# debug-directory entry the game carries).
set(CMAKE_CXX_LINK_OPTIONS_IPO "/INCREMENTAL:NO" "/LTCG:INCREMENTAL")
set(CMAKE_C_LINK_OPTIONS_IPO "/INCREMENTAL:NO" "/LTCG:INCREMENTAL")
message(STATUS "pilot iltcg hook: CMAKE_CXX_LINK_OPTIONS_IPO=${CMAKE_CXX_LINK_OPTIONS_IPO}")
