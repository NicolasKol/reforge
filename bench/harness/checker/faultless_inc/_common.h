/* Stand-in libc headers for the Faultless arm: declarations only, so that the preprocessed unit stays
   plain C without glibc's GNU extensions. Not used for compiling anything. */
#ifndef FL_COMMON_H
#define FL_COMMON_H
typedef unsigned long size_t;
typedef long ssize_t;
typedef long ptrdiff_t;
#define NULL ((void*)0)
#endif
