import pyroscope
import time
import random

# Pyroscope 설정
pyroscope.configure(
    application_name="my.python.app",
    server_address="http://localhost:4040",
)

# 다양한 호출 경로를 가진 함수들 정의
def compute_fibonacci(n):
    if n <= 1:
        return n
    return compute_fibonacci(n - 1) + compute_fibonacci(n - 2)

def sort_random_list():
    lst = [random.randint(0, 1000) for _ in range(1000)]
    lst.sort()
    return lst

def matrix_multiplication():
    size = 30
    A = [[random.random() for _ in range(size)] for _ in range(size)]
    B = [[random.random() for _ in range(size)] for _ in range(size)]
    C = [[0 for _ in range(size)] for _ in range(size)]
    for i in range(size):
        for j in range(size):
            for k in range(size):
                C[i][j] += A[i][k] * B[k][j]
    return C

def simulate_load():
    while True:
        choice = random.choice([1, 2, 3])
        if choice == 1:
            compute_fibonacci(10)
        elif choice == 2:
            sort_random_list()
        elif choice == 3:
            matrix_multiplication()
        time.sleep(0.1)

if __name__ == "__main__":
    simulate_load()