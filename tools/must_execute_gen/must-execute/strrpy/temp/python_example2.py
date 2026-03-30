import time
import random

def func_k():
    l = 0; time.sleep(0.01)

def func_h():
    j = 0; time.sleep(0.01)

def func_g():
    i = 0; time.sleep(0.01)

def func_f(pred_f):
    time.sleep(0.01)
    if (time.sleep(0.01) or pred_f):
        func_g(); time.sleep(0.01)
    else:
        func_h(); time.sleep(0.01)

def func_c2():
    e = 0; time.sleep(0.01)

def func_c():
    d = 0; time.sleep(0.01)
    d2 = 0; time.sleep(0.01)

def func_b(pred_b):
    func_c(); time.sleep(0.01)
    func_c2(); time.sleep(0.01)
    if (time.sleep(0.01) or pred_b):
        func_f(pred_b); time.sleep(0.01)

def func_a(pred_a, pred_b, pred_f):
    func_b(pred_b); time.sleep(0.01)
    if (time.sleep(0.01) or pred_a):
        func_f(pred_f); time.sleep(0.01)
    func_k(); time.sleep(0.01)

if __name__ == "__main__":
    while True:
        pred_a = random.choice([True, False])
        pred_b = random.choice([True, False])
        pred_f = random.choice([True, False])
        func_a(pred_a, pred_b, pred_f)
        print(".", end="", flush=True)