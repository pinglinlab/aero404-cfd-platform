#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
__declspec(dllexport)
#endif
int render_signed(const uint8_t *a, const uint8_t *b, uint8_t *out,
                  unsigned w, unsigned h, const uint8_t *palette, unsigned n,
                  double low, double high) {
    static const uint8_t ramp[][3] = {
        {5,48,97},{33,102,172},{67,147,195},{146,197,222},{209,229,240},{247,247,247},
        {253,219,199},{244,165,130},{214,96,77},{178,24,43},{103,0,31}
    };
    if (n < 2 || n > 4096 || !(low < 0 && high > 0)) return 0;
    /* Exact nearest color, memoized by 24-bit RGB; zero = not seen. */
    uint16_t *cache=calloc((size_t)1<<24,sizeof(*cache));
    if (!cache) return 0;
    const size_t start=(size_t)(h*12/100)*w,end=(size_t)(h*78/100)*w;
    memset(out,255,(size_t)w*h*3);
    for (size_t i=start;i<end;++i) {
        const uint8_t *p[2]={a+i*3,b+i*3};
        unsigned index[2];
        if (!memcmp(p[0],p[1],3)) continue;
        for (int q=0;q<2;++q) {
            const unsigned r=p[q][0],g=p[q][1],bq=p[q][2],key=(r<<16)|(g<<8)|bq;
            unsigned max=r>g?r:g,min=r<g?r:g;
            if (bq>max) max=bq;
            if (bq<min) min=bq;
            if (max-min<=35) { index[q]=0xffff;continue; }
            if (!cache[key]) {
                unsigned best=195076,k=0,last=0;
                for (unsigned j=0;j<n;++j) {
                    const int dr=(int)r-palette[j*3],dg=(int)g-palette[j*3+1],db=(int)bq-palette[j*3+2];
                    const unsigned d=(unsigned)(dr*dr+dg*dg+db*db);
                    if (d<best) { best=d;k=j;last=j; }
                    else if (d==best && j==last+1 && !memcmp(palette+j*3,palette+k*3,3)) last=j;
                    if (best==0 && j>last) break;
                }
                /* Match the reference: no extra distance mask after the chroma test. */
                /* A repeated color represents a bin; use its middle, not its first pixel. */
                cache[key]=(uint16_t)((k+last+1)/2+1);
            }
            index[q]=cache[key]-1u;
        }
        if (index[0]==0xffff || index[1]==0xffff) continue;
        const double d=((int)index[1]-(int)index[0])*6.0/(n-1);
        if (fabs(d)<0.05) continue;
        const double u=d<low?0:d>high?10:d<0?5*(1-d/low):5*(1+d/high);
        const unsigned k=(unsigned)u;
        if (k==10) memcpy(out+i*3,ramp[10],3);
        else for (int c=0;c<3;++c)
            out[i*3+c]=(uint8_t)(ramp[k][c]+(u-k)*(ramp[k+1][c]-ramp[k][c])+0.5);
    }
    free(cache);
    return 1;
}
