#pragma once
#include <cstdint>

namespace lab {

// ---- single inheritance -------------------------------------------------
struct Shape {
    int id_ = 0;
    virtual ~Shape();
    virtual double area() const = 0;
    virtual const char* name() const;
    virtual int sides() const;
};

struct Circle : Shape {
    double r_;
    explicit Circle(double r);
    double area() const override;
    const char* name() const override;
    int sides() const override;
};

struct Rect : Shape {
    double w_, h_;
    Rect(double w, double h);
    double area() const override;
    const char* name() const override;
    int sides() const override;
    virtual double diagonal() const;
};

// inherits area, sides and diagonal from Rect; overrides name only
struct Square final : Rect {
    explicit Square(double s);
    const char* name() const override;
};

// ---- multiple inheritance -----------------------------------------------
struct Serializable {
    virtual ~Serializable();
    virtual int serialize(char* buf, int n) const = 0;
    virtual int version() const;
};

struct Drawable {
    int layer_ = 1;
    virtual void draw() const = 0;
    virtual int layer() const;
};

struct Sprite : Shape, Serializable, Drawable {
    int frame_;
    explicit Sprite(int frame);
    double area() const override;
    const char* name() const override;
    int serialize(char* buf, int n) const override;
    void draw() const override;
    virtual int frame() const;
};

// ---- template instantiation ---------------------------------------------
template <class T>
struct Box : Shape {
    T v_;
    explicit Box(T v) : v_(v) {}
    double area() const override { return static_cast<double>(v_) * 6.0; }
    const char* name() const override;
    virtual T get() const { return v_; }
};

// ---- virtual inheritance ------------------------------------------------
struct Node {
    int n_ = 7;
    virtual ~Node();
    virtual int kind() const;
};

struct LeftNode : virtual Node {
    int l_ = 1;
    int kind() const override;
    virtual int left() const;
};

struct RightNode : virtual Node {
    int r_ = 2;
    virtual int right() const;
};

struct Diamond : LeftNode, RightNode {
    int d_ = 3;
    int kind() const override;
    int left() const override;
};

Shape* make_shape(int which, double a, double b);
Node* make_node(int which);
double total_area(Shape* const* shapes, int n);
int describe(const Shape& s, char* buf, int n);

}  // namespace lab
