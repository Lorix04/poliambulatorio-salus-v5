import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { matchRoute } from '../frontend/v2/js/router.mjs';
import { createApiClient } from '../frontend/v2/js/api-client.mjs';

const read=(path)=>readFile(new URL(path,import.meta.url),'utf8');

test('F43 Auditor export route never changes assigned role',()=>{
 assert.equal(matchRoute('/app/auditor/exports')?.role,'AUDITOR');
 assert.equal(matchRoute('/app/auditor/exports')?.name,'auditor-exports');
});
test('F43 Manager auxiliary workspaces are scoped to Health Manager',()=>{
 for(const page of ['overview','locations-rooms','staff'])assert.equal(matchRoute(`/app/manager/${page}`)?.role,'HEALTH_MANAGER');
});
test('F43 page module exposes all 9 scoped renderers',async()=>{
 const s=await read('../frontend/v2/js/governance-pages.mjs');
 for(const fn of ['auditorRegistry','auditorExports','governanceOrganization','governanceLocationsRooms','governanceOverview','governanceStaff','governanceServices','governancePractitioners','governancePrivacy','governanceCareRelationships'])assert.match(s,new RegExp(`export function ${fn}\\(`));
});
test('F43 export respects existing JSON API and authorization header contract',async()=>{
 const calls=[];
 const client=createApiClient({getCsrfToken:()=> 'csrf-local',fetchImpl:async(url,init)=>{
  calls.push({url,init});return {ok:true,status:200,json:async()=>({data:{manifest:{row_count:0},items:[]}}),headers:new Headers()};
 }});
 await client.exportAuditEvents({reason_code:'CHECK_AUDIT',outcome:'SUCCESS'});
 assert.equal(calls[0].url,'/api/v2/audit-exports');
 assert.equal(calls[0].init.headers['X-CSRF-Token'],'csrf-local');
 assert.deepEqual(JSON.parse(calls[0].init.body),{reason_code:'CHECK_AUDIT',outcome:'SUCCESS'});
});
test('F43 governance sources do not fabricate catalog mutations',async()=>{
 const s=await read('../frontend/v2/js/governance-pages.mjs');
 assert.doesNotMatch(s,/api\.createService|api\.createPractitioner|api\.createLocation|api\.createRoom/);
 assert.match(s,/api\.createPrivacyNotice/);
 assert.match(s,/api\.publishPrivacyNotice/);
});
test('F43 longitudinal creation and revocation use the scoped API and version precondition',async()=>{
 const calls=[];
 const client=createApiClient({getCsrfToken:()=> 'csrf-local',fetchImpl:async(url,init)=>{
  calls.push({url,init});
  return {ok:true,status:200,json:async()=>({data:{version:2}}),headers:new Headers()};
 }});
 const payload={patient_public_id:'patient',practitioner_public_id:'doctor',location_public_id:'site',
  valid_from:'2026-11-14T10:00:00Z',valid_until:'2026-11-15T10:00:00Z',reason_code:'CONTINUITY_OF_CARE'};
 await client.createCareRelationship(payload);
 await client.revokeCareRelationship('rel','END_OF_CARE',2);
 assert.deepEqual(calls.map(({url,init})=>[url,init.method,init.headers['X-CSRF-Token'],init.headers['If-Match'],JSON.parse(init.body)]),[
  ['/api/v2/care-relationships/longitudinal','POST','csrf-local',undefined,payload],
  ['/api/v2/care-relationships/rel/revoke','POST','csrf-local','"care-relationship:rel:2"',{reason_code:'END_OF_CARE'}],
 ]);
});
test('F43 governance styles load only inside design-system CSS',async()=>{
 const css=await read('../frontend/v2/identity.css');
 const g=await read('../frontend/v2/styles/governance.css');
 assert.match(css,/governance\.css/);
 assert.match(g,/max-width:47\.99rem/);
 assert.match(g,/max-width:22rem/);
});
