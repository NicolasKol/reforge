#pragma once
#include <cstdint>

namespace lab {

struct FieldDesc {
    const char* owner;
    const char* name;
    uint32_t offset;
    uint32_t size;
    int (*get)(const void*);
    void (*set)(void*, int);
    const FieldDesc* next;
};

struct TypeRegistry {
    static void add(FieldDesc* d);
    static const FieldDesc* find(const char* owner, const char* name);
    static int count();
};

struct Actor {
    int32_t _hp;
    int32_t _mana;
    float _speed;
    uint8_t _team;
    int64_t _guid;
    int16_t _level;
};

struct Wagon {
    int32_t _wheels;
    int32_t _cargo;
    char _tag[12];
    int32_t _owner;
};

struct Vec3 {
    float _x, _y, _z;
};

#pragma pack(push, 1)
struct PackedHeader {
    uint8_t _kind;
    uint32_t _length;
    uint16_t _crc;
};
#pragma pack(pop)

void touch_registrations();
int dump_fields(char* buf, int n);

}  // namespace lab
