#include "_common.h"
void *malloc(size_t n);
void *calloc(size_t n, size_t sz);
void *realloc(void *p, size_t n);
void free(void *p);
int abs(int x);
long labs(long x);
void exit(int code);
void abort(void);
int atoi(const char *s);
long strtol(const char *s, char **end, int base);
void qsort(void *b, size_t n, size_t sz, int (*cmp)(const void *, const void *));
#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
