# `Example.cpp`

## Data

### Stack Traces

- T1: a:38-b:33-c:28
- T2: a:38-b:33-c:29
- T3: a:38-b:34-c2:24
- T4: a:39
- T5: a:40-f:16
  - Only possible in X2 and X3
- T6: a:40-f:17-g:12
  - Only possible in X2
- T7: a:40-f:19-h:8
  - Only possible in X3
- T8: a:42-k:4

### Executions

- X1: a b c c2 k
  - Possible stack traces: T1, T2, T3, T4, T8
- X2: a b c c2 f g k
  - Possible stack traces: T1, T2, T3, T5, T6, T8
- X3: a b c c2 f h k
  - Possible stack traces: T1, T2, T3, T5, T7, T8

### Basic blocks

- B1: {a:38, a:39}
- B1': {a:42}
- B2: {a:40}
- B3: {b:33, b:34}
- B4: {c:28, c:29}
- B5: {c2:24}
- B6: {f:16}
- B7: {f:17}
- B8: {f:19}
- B9: {g:12}
- B10: {h:8}
- B11: {k:4}

### Basic block dependencies

- B1 -may--> B2
- B1 -must-> B3
- B3 -must-> B4
- B3 -must-> B5
- B2 -must-> B6
- B6 -may--> B7
- B6 -may--> B8
- B7 -must-> B9
- B8 -must-> B10
- B1 -must-> B1'
- B1' -must-> B11

### Calling context

- B1: a -> b
- B1': a -> k
- B2: a -> f
- B3: b -> c, c2
- B7: f -> g
- B8: f -> h

### Graph

```mermaid
graph LR;

a38 --calls--> F_b
a40 --calls--> F_f
a42 --calls--> F_k
b33 --calls--> F_c
b34 --calls--> F_c2
f17 --calls--> F_g
f19 --calls--> F_h

B_1 --may--> B_2
B_1 --must--> B_3
B_3 --must--> B_4
B_3 --must--> B_5
B_2 --must--> B_6
B_6 --may--> B_7
B_6 --may--> B_8
B_7 --must--> B_9
B_8 --must--> B_10
B_1 --must--> B_1p
B_2 --must--> B_1p
B_1p --must--> B_11

subgraph F_a["Function a"]
    style F_a fill:#f9f,stroke:#333,stroke-width:4px
    B_1
    B_2
    B_1p
end

subgraph F_b["Function b"]
    style F_b fill:#f9f,stroke:#333,stroke-width:4px
    B_3
end

subgraph F_c["Function c"]
    style F_c fill:#f9f,stroke:#333,stroke-width:4px
    B_4
end

subgraph F_c2["Function c2"]
    style F_c2 fill:#f9f,stroke:#333,stroke-width:4px
    B_5
end

subgraph F_f["Function f"]
    style F_f fill:#f9f,stroke:#333,stroke-width:4px
    B_6
    B_7
    B_8
end

subgraph F_g["Function g"]
    style F_g fill:#f9f,stroke:#333,stroke-width:4px
    B_9
end

subgraph F_h["Function h"]
    style F_h fill:#f9f,stroke:#333,stroke-width:4px
    B_10
end

subgraph F_k["Function k"]
    style F_k fill:#f9f,stroke:#333,stroke-width:4px
    B_11
end

subgraph B_1["B1"]
    a38(a:38)
    a39(a:39)
end

subgraph B_2["B2"]
    a40(a:40)
end

subgraph B_1p["B1'"]
    a42(a:42)
end

subgraph B_3["B3"]
    b33(b:33)
    b34(b:34)
end

subgraph B_4["B4"]
    c28(c:28)
    c29(c:29)
end

subgraph B_5["B5"]
    c224(c2:24)
end

subgraph B_6["B6"]
    f16(f:16)
end

subgraph B_7["B7"]
    f17(f:17)
end

subgraph B_8["B8"]
    f19(f:19)
end

subgraph B_9["B9"]
    g12(g:12)
end

subgraph B_10["B10"]
    h8(h:8)
end

subgraph B_11["B11"]
    k4(k:4)
end

```


## Hypotheses to ask

