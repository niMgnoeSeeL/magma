int FLAG1, FLAG2;

void k() {
    int l;
}

void h() {
    int j;
}

void g() {
    int i;
}

void f() {
    if (FLAG1) {
        g();
    } else {
        h();
    }
}

void c2() {
    int e;
}

void c() {
    int d;
    int d2;
}

void b() {
    c();
    c2();
}

void a () {
    b();
    if (FLAG2) {
        f();
    }
    k();
}