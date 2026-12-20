class C04P09B {
    int run(int a, int b, int c) {
int x=(a&15)^(b&7); int unused = (a&7)^(b|2); return x+c;
    }
}
