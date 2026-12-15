import json, sys, collections
a = set(map(tuple, json.load(open(sys.argv[1]))))  # fuzz
b = set(map(tuple, json.load(open(sys.argv[2]))))  # brickbots
print("fuzz", len(a), "brickbots", len(b), "fuzz-only", len(a-b), "brickbots-only", len(b-a))
c = collections.Counter(f for f, _ in b - a)
print(c.most_common(20))
