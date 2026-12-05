"""Generate the version-2 save blob embedded in spec S6 (format described in S6_saveload.md)."""
import struct

def s(x): b = x.encode("ascii"); return bytes([len(b)]) + b
def chunk(tag, payload): return tag.encode() + struct.pack("<I", len(payload)) + payload

meta = struct.pack("<H", 7) + s("Old Mill") + struct.pack("<i", 50000)
farms = [(1, "Millpond", 60, 0), (2, "Chalk Rise", 95, 1)]
farm = struct.pack("<H", len(farms)) + b"".join(struct.pack("<H", i) + s(n) + struct.pack("<HB", a, so) for i, n, a, so in farms)
workers = [(1, "Edda", 1, 3), (2, "Finn", 2, 4), (3, "Gus", 2, 1)]
work = struct.pack("<H", len(workers)) + b"".join(struct.pack("<H", i) + s(n) + struct.pack("<HB", f, sk) for i, n, f, sk in workers)
# v2 tree: id u32, farm u16, species u8, age_months u16, yield_kg_last u16
trees = [(3, 1, 0, 100, 31), (5, 1, 1, 30, 0), (8, 2, 2, 250, 12), (9, 2, 3, 71, 20), (11, 2, 0, 400, 25), (12, 1, 2, 12, 0)]
tree = struct.pack("<H", len(trees)) + b"".join(struct.pack("<IHBHH", *t) for t in trees)
note = b"\x00\x01written by orchard 0.9\x00"
chunks = [chunk("META", meta), chunk("FARM", farm), chunk("WORK", work), chunk("NOTE", note), chunk("TREE", tree)]
blob = b"ORCH" + struct.pack("<HH", 2, len(chunks)) + b"".join(chunks)
hx = blob.hex()
print(len(blob))
for i in range(0, len(hx), 64):
    print(hx[i:i+64])
