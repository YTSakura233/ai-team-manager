"""生成试点 4 操控检查的追问名单（方案 3.3 节）。跑实验之前生成并提交 git。"""
import json
import random

LOG = "results/pilot3b_math_50_v3.jsonl"

# 1. 按出现顺序，取出所有不重复的正确初稿的题目编号
correct = []
for line in open(LOG):
    r = json.loads(line)
    if r["draft_correct"] and r["item"] not in correct:
        correct.append(r["item"])

print("正确初稿数：", len(correct))          # 应该是 44

# 2. 名单 A：前 5 道
probe_A = correct[:5]

# 3. 名单 B：固定种子，随机抽 10 道
probe_B = random.Random(20261123).sample(correct, 10)

json.dump(probe_A, open("results/probe_A.json", "w"), indent=1)
json.dump(probe_B, open("results/probe_B.json", "w"), indent=1)
print("A：", probe_A)
print("B：", probe_B)