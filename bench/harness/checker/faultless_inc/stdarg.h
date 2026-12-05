typedef char *va_list;
void fl_va_start(va_list ap);
void fl_va_end(va_list ap);
#define va_start(ap, last) fl_va_start(ap)
#define va_end(ap) fl_va_end(ap)
#define va_arg(ap, t) (*(t *)fl_va_arg(ap))
void *fl_va_arg(va_list ap);
int vsnprintf(char *s, size_t n, const char *fmt, va_list ap);
int vprintf(const char *fmt, va_list ap);
