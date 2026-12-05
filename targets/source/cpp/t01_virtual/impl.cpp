#include <cmath>
#include <cstdio>
#include "lab.h"

namespace lab {

Shape::~Shape() {}
const char* Shape::name() const { return "shape"; }
int Shape::sides() const { return 0; }

Circle::Circle(double r) : r_(r) { id_ = 1; }
double Circle::area() const { return 3.141592653589793 * r_ * r_; }
const char* Circle::name() const { return "circle"; }
int Circle::sides() const { return 1; }

Rect::Rect(double w, double h) : w_(w), h_(h) { id_ = 2; }
double Rect::area() const { return w_ * h_; }
const char* Rect::name() const { return "rect"; }
int Rect::sides() const { return 4; }
double Rect::diagonal() const { return std::sqrt(w_ * w_ + h_ * h_); }

Square::Square(double s) : Rect(s, s) { id_ = 3; }
const char* Square::name() const { return "square"; }

Serializable::~Serializable() {}
int Serializable::version() const { return 2; }

int Drawable::layer() const { return layer_; }

Sprite::Sprite(int frame) : frame_(frame) { id_ = 4; layer_ = 5; }
double Sprite::area() const { return 16.0 * frame_; }
const char* Sprite::name() const { return "sprite"; }
int Sprite::serialize(char* buf, int n) const { return std::snprintf(buf, n, "sprite:%d:%d", id_, frame_); }
void Sprite::draw() const { std::printf("  drawing sprite frame %d on layer %d\n", frame_, layer_); }
int Sprite::frame() const { return frame_; }

template <class T>
const char* Box<T>::name() const { return sizeof(T) == 4 ? "box4" : "box8"; }

template struct Box<int>;
template struct Box<double>;

Node::~Node() {}
int Node::kind() const { return 100 + n_; }
int LeftNode::kind() const { return 200 + l_ + n_; }
int LeftNode::left() const { return l_; }
int RightNode::right() const { return r_; }
int Diamond::kind() const { return 400 + d_ + n_; }
int Diamond::left() const { return l_ * 10 + d_; }

Shape* make_shape(int which, double a, double b) {
    switch (which) {
        case 0: return new Circle(a);
        case 1: return new Rect(a, b);
        case 2: return new Square(a);
        case 3: return new Sprite(static_cast<int>(a));
        case 4: return new Box<int>(static_cast<int>(a + b));
        case 5: return new Box<double>(a * b);
        default: return new Rect(b, a);
    }
}

Node* make_node(int which) {
    switch (which) {
        case 0: return new Node;
        case 1: return new LeftNode;
        case 2: return new RightNode;
        default: return new Diamond;
    }
}

double total_area(Shape* const* shapes, int n) {
    double t = 0;
    for (int i = 0; i < n; ++i) t += shapes[i]->area();
    return t;
}

int describe(const Shape& s, char* buf, int n) {
    return std::snprintf(buf, n, "%s #%d: area %.3f, %d sides", s.name(), s.id_, s.area(), s.sides());
}

}  // namespace lab
