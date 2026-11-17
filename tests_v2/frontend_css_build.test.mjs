import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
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
  const until=async predicate=>{
    const deadline=Date.now()+10000;
    while(!await predicate()){
      assert.ok(Date.now()<deadline,'Watcher timeout '+trace);
      await pause(40);
    }
  };
  await until(async()=> (await readFile(output,'utf8')).includes('.watchprobe{color:red}'));
  await writeFile(source,'.watchprobe{color:blue}');
  await until(async()=> /\.watchprobe\{color:(?:#00f|blue)\}/.test(await readFile(output,'utf8')));
  await writeFile(source,'.watchprobe{');
  await until(()=>trace.includes('Unclosed block'));
  assert.match(await readFile(output,'utf8'),/\.watchprobe\{color:(?:#00f|blue)\}/);
  await writeFile(source,'.watchprobe{color:green}');
  await until(async()=> (await readFile(output,'utf8')).includes('.watchprobe{color:green}'));
  console.log('PASS deterministic build, real utility discovery, invalid CSS, watch updates and recovery');
} finally {
  if(child){child.kill();await new Promise(resolve=>child.once('exit',resolve));}
  await rm(path.join(root,'frontend/v2/styles/remediation-build-watch-fixture.css'),{force:true});
  assert.ok(path.resolve(scratch).startsWith(path.resolve(root)+path.sep));
  await rm(scratch,{recursive:true,force:true});
}
});
