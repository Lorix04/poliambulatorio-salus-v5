/** Contract-shaped, entirely synthetic component data; no production API. */
export async function setupAdmin() {
  const admin = await import('/js/administration-pages.mjs');
  const shells = await import('/js/shells.mjs');
  const users = Array.from({length: 12}, (_, i) => ({public_id:`u${i+1}`,display_name:`Persona ${i+1}`,email:`persona${i+1}@demo.example.com`,employee_code:`QA${i+1}`,status:i===2?'SUSPENDED':'ACTIVE',version:1,updated_at:'2026-11-08T09:00:00Z',created_at:'2026-09-12T10:00:00Z',last_access_at:'2026-11-08T10:00:00Z',active_session_count:1,assignment:{role_code:i===1?'DOCTOR':'RECEPTION',role_name:i===1?'Medico':'Reception',organization:'Organizzazione demo',organization_public_id:'org1',location:'Sede demo',location_public_id:'loc1'}}));
  const roles=[{public_id:'role1',code:'RECEPTION',display_name:'Reception'},{public_id:'role2',code:'DOCTOR',display_name:'Medico'}];
  const options={roles,organizations:[{public_id:'org1',name:'Organizzazione demo'}],locations:[{public_id:'loc1',organization_public_id:'org1',name:'Sede demo'}]};
  window.contract={calls:[],mode:'pending',users,roles,options};
  const wrap=items=>({payload:{items,page:1,page_size:25,links:{next:null,prev:null},total:items.length},headers:new Headers({'ETag':'"qa-contract"'})});
  const api={
    listAdminRoles:async()=>wrap(roles),
    listAdminUsers:async query=>{contract.calls.push({method:'users',query});const found=users.filter(u=>(!query.q||(u.display_name+' '+u.email).toLowerCase().includes(query.q.toLowerCase()))&&(!query.status||u.status===query.status)&&(!query.role_code||u.assignment.role_code===query.role_code));const size=Number(query.page_size),page=Number(query.page);return {payload:{items:found.slice((page-1)*size,page*size),page,page_size:size,total:found.length,links:{next:page*size<found.length?'next':null,prev:page>1?'prev':null}}};},
    // C02.1 review R4: contract.failGetAdminUser=true makes the next detail read fail once, like a transient outage.
    getAdminUser:async id=>{if(contract.failGetAdminUser){contract.failGetAdminUser=false;throw Object.assign(Error('unavailable'),{status:503,code:'SERVICE_UNAVAILABLE'});}return {payload:{data:users.find(u=>u.public_id===id)},headers:new Headers({'ETag':'"qa-user"'})};},
    listAdminUserSessions:async()=>wrap([{public_id:'session1',last_seen_at:'2026-11-08T10:30:00Z',idle_expires_at:'2026-11-08T11:30:00Z',absolute_expires_at:'2026-11-09T10:30:00Z'}]),
    getProvisioningOptions:async()=>options,
    provisionStaffAccount:values=>{contract.calls.push({method:'provision',values});return new Promise((resolve,reject)=>{contract.resolve=()=>resolve({public_id:'created-qa',delivery_succeeded:true});contract.reject=(status=409)=>reject({status});});},
    changeAdminUserStatus:async()=>{throw Error('Unexpected mutative action in component test');},
    revokeAdminUserSessions:async()=>{throw Error('Unexpected session revocation');},
    // C02.1: assisted MFA reset; contract.mfaReset='reauth' answers like a stale administrator session (403).
    resetAdminUserMfa:async(id,body)=>{contract.calls.push({method:'mfaReset',id,body});if(contract.mfaReset==='reauth')throw Object.assign(Error('stale'),{status:403,code:'REAUTHENTICATION_REQUIRED'});}
  };
  contract.api=api;
  const session={active_role:{role_code:'SYSADMIN',role_display_name:'Amministratore',user_role_public_id:'qa-role'},principal:{display_name:'QA Administrator',email:'qa@demo.example.com'},account_context:'ADMINISTRATION',capabilities:['identity.user.read','identity.user.manage','identity.role.read','identity.session.manage','audit.read.security']};
  contract.session=session;
  contract.mount=name=>{
    const content=name==='users'?admin.administrationUsers({api}):name==='detail'?admin.administrationUserDetail({api,id:'u1'}):admin.administrationNewAccount({api,navigate:()=>{}});
    document.querySelector('#app').replaceChildren(shells.administrationShell({session,store:{hasCapability:cap=>session.capabilities.includes(cap)},api,path:'/administration/users'+(name==='users'?'':name==='detail'?'/u1':'/new'),logout:()=>{},content}));
  };
}
