// liquid_wipe : build_sd.py が出す liquid_wipe_map（128x64 RGBA8）を読むワイプ
// テクスチャ設定: Bilinear / Clamp / ミップなし / sRGB オフ / 無圧縮 / アルファ乗算なし
//   RG = 歪んだ横・縦座標、BA = 右に1テクセルずらした同じ値
precision highp float;   // WebGL2 (GLSL ES 3.00)。先頭に #version 300 es を付ける
in vec2 uv;              // 左上が (0,0)
out vec4 o;

uniform sampler2D map;
uniform float t;         // 進行度 0..1
uniform float sharp;     // 山の鋭さ 0.85（必ず 1 未満）
uniform float height;    // 立ち上がる高さ 0.16
uniform float width;     // 山の細さ 2.5
uniform float edgeW;     // 縁の太さ 0.05

const vec2 sz = vec2(128., 64.);
const vec3 HOLE = vec3(0.);           // 抜けた所
const vec3 EDGE = vec3(.2, .4, 1.);   // 縁 #3366FF
const vec3 BODY = vec3(1.);           // 幕

// 2回読みの2次Bスプライン（横は BA の1テクセルずらしでまかなう）
vec2 sampleT(vec2 uv){
  vec2 p = uv*(sz-2.)+1., i = floor(p), f = p-i;
  float e  = .5*(.5+f.x - sqrt(.25+f.x-f.x*f.x));
  float al = .5*(1.-f.x)*(1.-f.x)/(1.-e);
  float x  = (i.x-.5+e)/sz.x;
  // 1回読みにするなら、ここから下を次の2行に差し替える（縦に少し角が残る）
  //   vec4 q = texture(map, vec2(x, p.y/sz.y));
  //   return mix(q.ba, q.rg, al);
  float s  = 1.-.5*f.y*f.y, w0 = .5*(1.-f.y)*(1.-f.y);
  vec4 q = mix(texture(map, vec2(x,(i.y+1.5)/sz.y)),
               texture(map, vec2(x,(i.y-.5+(s-w0)/s)/sz.y)), s);
  return mix(q.ba, q.rg, al);
}

// 座標 → 抜ける時刻
float tm(vec2 q){
  float C = pow(max(1.-q.x*q.x, 0.), width);
  float d = q.y - height;
  return q.y - sharp*C*.5*(d+sqrt(d*d+.0025));
}

void main(){
  vec2 q = sampleT(uv)*vec2(2.5,1.4) - vec2(1.25,.15);   // 横 -1..1、縦 0..1（下が0）
  float w = edgeW*(1.+.45*smoothstep(.15,.5,q.y)*sin(q.x*5.+q.y*4.));
  float a = tm(q);
  float b = min(a, tm(q - vec2(clamp(q.x,-1.,1.)*.45*w, w)));
  vec2  T = vec2(a, b);
  float tt = mix(-.02, 1.25, t*t);
  vec2  c = clamp((T-tt)/max(fwidth(T), vec2(1e-5))+.5, 0., 1.) * step(t, .9999);
  o = vec4(mix(HOLE, mix(EDGE, BODY, c.y), c.x), 1.);    // 次の画面を見せるなら c.x をアルファに
}
