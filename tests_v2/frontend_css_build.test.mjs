import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, rename, rm } from 'node:fs/promises';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { setTimeout as pause } from 'node:timers/promises';

const root=fileURLToPath(new URL('../',import.meta.url));

test('CSS build preserves tokens, discovers utilities and recovers from errors in watch mode', async () => {
const script=path.join(root,'scripts/build_css.mjs');
const scratch=await mkdtemp(path.join(root,'publication-evidence-build-'));
const input=path.join(scratch,'fixture.css');
const output=path.join(scratch,'result.css');
const run=()=>spawnSync(process.execPath,[script,'-i',input,'-o',output],{cwd:root,encoding:'utf8'});
let child;
try {
  await writeFile(input,'@import "../frontend/v2/styles/tailwind.input.css";\n@source inline("tw:bg-salus-600");\n.probe{color:red}');
  const first=run();
  assert.equal(first.status,0,first.stderr);
  const css=await readFile(output,'utf8');
  assert.match(css,/--tw-color-salus-600/);
  assert.match(css,/\.tw\\:bg-salus-600/);
  assert.match(css,/\.probe\{color:red\}/);
  assert.equal(run().status,0);
  assert.equal(await readFile(output,'utf8'),css);
  await writeFile(input,'.probe{');
  assert.notEqual(run().status,0);
  assert.equal(await readFile(output,'utf8'),css,'Failed build must preserve previous output');
  await writeFile(input,'.probe{color:red}');
  const source=path.join(root,'frontend/v2/styles/remediation-build-watch-fixture.css');
  await writeFile(source,'.watchprobe{color:red}');
  child=spawn(process.execPath,[script,'--watch','-i',source,'-o',output],{cwd:root,stdio:['ignore','pipe','pipe']});
  let trace='';child.stdout.on('data',bytes=>{trace+=bytes});child.stderr.on('data',bytes=>{trace+=bytes});
  // C05.1 §14: an early watcher exit is part of the failure trace (it used to surface only as a hang).
  child.once('exit',(code,signal)=>{trace+=`\n[watcher exited code=${code} signal=${signal}]`});
  const until=async predicate=>{
    const deadline=Date.now()+10000;
    while(!await predicate()){
      assert.ok(Date.now()<deadline,'Watcher timeout '+trace);
      await pause(40);
    }
  };
  // C05.1 §14 (T04), two root causes seen under full-suite load on Windows:
  // (1) polling readFile(output) while the watcher renames its temp file over it fails that rename with EPERM (sharing
  //     violation) and the update is lost: the output is read only after a new «CSS generated» event;
  // (2) writeFile(source) truncates first, so the watcher can build the EMPTY source and publish an empty output: the
  //     source is replaced atomically (written in the scratch folder, then renamed into the watched folder).
  const generated=()=>trace.split('CSS generated').length-1;
  const put=async text=>{const temporary=path.join(scratch,'watch-source.tmp');await writeFile(temporary,text);await rename(temporary,source);};
  const rebuiltTo=async(before,pattern)=>{let seen=before;let css='';
    await until(async()=>{const now=generated();if(now===seen)return false;seen=now;css=await readFile(output,'utf8');return pattern.test(css);});
    return css;};
  assert.match(await rebuiltTo(0,/\.watchprobe\{color:red\}/),/\.watchprobe\{color:red\}/);
  let builds=generated(); await put('.watchprobe{color:blue}');
  assert.match(await rebuiltTo(builds,/\.watchprobe\{color:(?:#00f|blue)\}/),/\.watchprobe\{color:(?:#00f|blue)\}/);
  await put('.watchprobe{');
  await until(()=>trace.includes('Unclosed block'));
  assert.match(await readFile(output,'utf8'),/\.watchprobe\{color:(?:#00f|blue)\}/);
  builds=generated(); await put('.watchprobe{color:green}');
  assert.match(await rebuiltTo(builds,/\.watchprobe\{color:green\}/),/\.watchprobe\{color:green\}/);
  console.log('PASS deterministic build, real utility discovery, invalid CSS, watch updates and recovery');
} finally {
  // C05.1 §14 (T03): waiting for 'exit' on a watcher that had already exited never resolved and hung the whole suite.
  if(child&&child.exitCode===null&&child.signalCode===null){const exited=new Promise(resolve=>child.once('exit',resolve));child.kill();await exited;}
  await rm(path.join(root,'frontend/v2/styles/remediation-build-watch-fixture.css'),{force:true});
  assert.ok(path.resolve(scratch).startsWith(path.resolve(root)+path.sep));
  await rm(scratch,{recursive:true,force:true});
}
});
