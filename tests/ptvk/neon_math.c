/* GLideN64's matrix and vector functions in C (c_) and with NEON (n_) on the same random numbers. See tools/t_neon.sh */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#define P(p) void p##_gli_MultMatrix(float a[4][4], float b[4][4], float d[4][4]); void p##_gli_TransformVectorNormalize(float *, float m[4][4]); \
 void p##_gli_InverseTransformVectorNormalize(float *, float *, float m[4][4]); void p##_gli_InverseTransformVectorNormalizeN(float s[][3], float d[][3], float m[4][4], unsigned); void p##_gli_Normalize(float *);
P(c) P(n)
static float rnd(void) { return (float)((rand() / (double)RAND_MAX * 2 - 1) * pow(2, rand() % 14 - 4)); }
static double worst[5]; static long same[5], all[5];
static void cmp(int k, const float *a, const float *b, int n, double scale)
{ for (int i = 0; i < n; i++) { double e = fabs((double)a[i] - b[i]) / scale; if (e > worst[k] || e != e) worst[k] = e; same[k] += !memcmp(a + i, b + i, 4); all[k]++; } }
int main(void)
{
	static const char *nm[] = { "MultMatrix", "TransformVectorNormalize", "InverseTransformVectorNormalize", "...NormalizeN", "Normalize" };
	for (int t = 0; t < 200000; t++) {
		float a[4][4], b[4][4], x[4][4], y[4][4], v[4], w[4], s[9][3], d[9][3], e[9][3]; double big = 1e-30;
		for (int i = 0; i < 16; i++) a[0][i] = rnd(), b[0][i] = rnd();
		c_gli_MultMatrix(a, b, x); n_gli_MultMatrix(a, b, y); for (int i = 0; i < 16; i++) if (fabs(x[0][i]) > big) big = fabs(x[0][i]); cmp(0, x[0], y[0], 16, big);
		for (int i = 0; i < 4; i++) v[i] = w[i] = rnd(); c_gli_TransformVectorNormalize(v, a); n_gli_TransformVectorNormalize(w, a); cmp(1, v, w, 3, 1);
		for (int i = 0; i < 27; i++) s[0][i] = rnd(); c_gli_InverseTransformVectorNormalize(s[0], d[0], a); n_gli_InverseTransformVectorNormalize(s[0], e[0], a); cmp(2, d[0], e[0], 3, 1);
		int n = 1 + rand() % 9; c_gli_InverseTransformVectorNormalizeN(s, d, a, n); n_gli_InverseTransformVectorNormalizeN(s, e, a, n); cmp(3, d[0], e[0], n * 3, 1);
		for (int i = 0; i < 3; i++) v[i] = w[i] = rnd(); c_gli_Normalize(v); n_gli_Normalize(w); cmp(4, v, w, 3, 1);
	}
	for (int k = 0; k < 5; k++) printf("%-32s %ld values, %.1f%% bit-identical, worst error %.2e\n", nm[k], all[k], 100. * same[k] / all[k], worst[k]);
	float zm[4][4]; memset(zm, 0, sizeof zm); float zv[9][3], zo[9][3]; memset(zv, 0, sizeof zv); int bad = 0; float z[3] = {0}, q[3] = {0}; c_gli_Normalize(z); n_gli_Normalize(q); bad += q[0] != 0; float w4[4] = {0}; n_gli_TransformVectorNormalize(w4, zm); bad += w4[0] != 0; n_gli_InverseTransformVectorNormalize(zv[0], zo[0], zm); bad += zo[0][0] != 0; n_gli_InverseTransformVectorNormalizeN(zv, zo, zm, 9); for (int i = 0; i < 27; i++) bad += zo[0][i] != 0; printf("zero vectors not left at zero: %d\n", bad);
}
