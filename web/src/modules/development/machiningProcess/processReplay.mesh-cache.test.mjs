import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import ts from 'typescript';
const require=createRequire(import.meta.url);
require.extensions['.ts']=(m,f)=>m._compile(ts.transpileModule(readFileSync(f,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,f);
const replay=require('./processReplay.ts');
delete require.extensions['.ts'];

function signature(surface){
  const {positions:p,normals:n}=surface,area=[0,0,0,0,0,0],bounds=[Infinity,Infinity,Infinity,-Infinity,-Infinity,-Infinity];
  const faces=new Set();
  for(let i=0;i<p.length;i+=18){
    const axis=n[i]!==0?0:n[i+1]!==0?1:2,sign=n[i+axis],u=(axis+1)%3,v=(axis+2)%3;
    const coords=Array.from({length:6},(_,j)=>[p[i+j*3],p[i+j*3+1],p[i+j*3+2]]);
    const plane=Math.round(coords[0][axis]*2),u0=Math.round(Math.min(...coords.map(c=>c[u]))*2),u1=Math.round(Math.max(...coords.map(c=>c[u]))*2),v0=Math.round(Math.min(...coords.map(c=>c[v]))*2),v1=Math.round(Math.max(...coords.map(c=>c[v]))*2);
    for(let x=u0;x<u1;x++)for(let y=v0;y<v1;y++){const key=[axis,sign,plane,x,y].join(':');assert.ok(!faces.has(key),`duplicate face ${key}`);faces.add(key);}
  }
  for(let i=0;i<p.length;i+=9){
    const a=p.slice(i,i+3),b=p.slice(i+3,i+6),c=p.slice(i+6,i+9),u=b.map((x,k)=>x-a[k]),v=c.map((x,k)=>x-a[k]);
    const cross=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]];
    const axis=n[i]!==0?0:n[i+1]!==0?1:2,sign=n[i+axis];
    assert.ok(Math.abs(cross[axis])>0);assert.equal(Math.sign(cross[axis]),sign);
    area[2*axis+(sign<0?0:1)]+=Math.abs(cross[axis])/2;
    for(let j=0;j<9;j++) {const k=j%3;bounds[k]=Math.min(bounds[k],p[i+j]);bounds[k+3]=Math.max(bounds[k+3],p[i+j]);}
  }
  return {area,bounds,faces:[...faces].sort()};
}
test('chunk cache matches global oriented area and bounds across forward/backward boundary seeks',()=>{
  for(const ArrayType of [Uint16Array,Uint32Array]){
    const shape=[7,5,4],values=new ArrayType(shape.reduce((a,b)=>a*b));
    for(let i=0;i<values.length;i++)values[i]=i%13===0?(ArrayType===Uint16Array?65535:4294967295):1+(i*17)%19;
    const retained=ArrayType===Uint16Array?65535:4294967295;
    const cache=replay.createIncrementalRemovalSurface(values,shape,0.5,[10,20,30],retained,1,2);
    for(const cutoff of [0,1,5,11,18,3,0,19,19]){
      const got=cache.build(cutoff),ref=replay.buildRemovalSurface(values,shape,0.5,[10,20,30],cutoff,retained,1);
      assert.deepEqual(signature(got),signature(ref),`cutoff=${cutoff}`);
      assert.strictEqual(cache.build(cutoff),got);
    }
    cache.clear();assert.deepEqual(signature(cache.build(6)),signature(replay.buildRemovalSurface(values,shape,0.5,[10,20,30],6,retained,1)));
  }
});
