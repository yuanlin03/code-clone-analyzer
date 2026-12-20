class C04P05B {
    int run(int a, int b, int c) {
int x=(a|b)&7; int unused = (a|b)&c; return x+c;
    }
}
