export function createReportController({ api }) {
  let selected = null;
  const capture = (result) => (selected = {...result.payload.data, etag:result.headers.get("ETag")});
  return {
    selected: () => selected,
    clear() { selected = null; },
    list: (page) => api.listReports(page),
    async load(id) { return capture(await api.getReport(id)); },
    async create(encounter, reportType, body) { const row=capture(await api.createReport(encounter,{report_type:reportType,body})); return this.load(row.public_id); },
    async change(action, body={}) {
      if (!selected) throw new Error("Seleziona un referto.");
      const result=await api.changeReport(selected.public_id,action,body,selected.etag);
      capture(result);
      return this.load(selected.public_id);
    },
  };
}

export function mountReports({ api, store, root, message }) {
  const controller=createReportController({api});
  let page=1;
  const list=root.querySelector('[data-reports="list"]');
  const detail=root.querySelector('[data-reports="detail"]');
  const editor=root.querySelector('[data-reports="editor"]');
  const render=() => {
    const row=controller.selected();
    detail.textContent=row ? JSON.stringify(row,null,2) : "Nessun referto selezionato.";
    editor.hidden=!store.hasCapability("report.manage");
    editor.elements.body.value=row?.versions?.at(-1)?.body ?? "";
    root.querySelector('[data-reports="upload"]').hidden=!row?.versions?.length || !store.hasCapability("document.upload");
    root.querySelector('[data-reports="documents"]').replaceChildren(...(row?.versions??[]).flatMap(version=>(version.documents??[]).map(doc=>{
      const button=document.createElement("button");button.type="button";button.textContent=`Scarica allegato — versione ${version.version_no}`;
      button.onclick=()=>run(button,async()=>{const blob=await api.downloadDocument(doc.public_id);const url=URL.createObjectURL(blob);const link=document.createElement("a");link.href=url;link.download="document";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});return button;
    })));
    for (const button of root.querySelectorAll('[data-report-action]')) {
      const action=button.dataset.reportAction;
      button.disabled=!row || (action === "draft" || action === "finalize" ? row.status !== "DRAFT" : action === "amendments" ? !["FINAL","AMENDED"].includes(row.status) : row.status === "ENTERED_IN_ERROR");
      button.hidden=!store.hasCapability("report.manage");
    }
  };
  const run=async (button, callback) => {
    button.disabled=true;
    try { await callback(); } catch(error) { message(error.message); }
    finally { button.disabled=false; render(); }
  };
  async function reload() {
    const result=await controller.list(page);
    list.replaceChildren(...result.payload.items.map(row=>{
      const button=document.createElement("button"); button.type="button";
      button.textContent=`${row.report_type} — ${row.status}`;
      button.addEventListener("click",()=>run(button,async()=>{await controller.load(row.public_id);render();}));
      return button;
    }));
    root.querySelector('[data-reports="previous"]').disabled=page===1;
    root.querySelector('[data-reports="next"]').disabled=!result.payload.links.next;
  }
  root.querySelector('[data-reports="reload"]').onclick=()=>reload().catch(e=>message(e.message));
  for (const direction of ["previous","next"]) root.querySelector(`[data-reports="${direction}"]`).onclick=()=>{page+=direction==="next"?1:-1;reload().catch(e=>message(e.message));};
  editor.onsubmit=event=>{event.preventDefault();run(editor.querySelector('[type="submit"]'),async()=>{await controller.create(editor.elements.encounter.value,editor.elements.report_type.value,editor.elements.body.value);await reload();});};
  for(const button of root.querySelectorAll('[data-report-action]')) button.onclick=()=>{
    const action=button.dataset.reportAction;
    const dialog=root.querySelector("dialog");
    const execute=()=>run(button,async()=>{const values={body:editor.elements.body.value};if(action==="amendments"){values.reason_code=editor.elements.reason.value;values.base_version=controller.selected().versions.at(-1).version_no;}if(action==="entered-in-error"){delete values.body;values.reason_code=editor.elements.reason.value;}await controller.change(action,action==="finalize"?{}:values);await reload();});
    if(action==="draft") execute(); else {
      dialog.querySelector("p").textContent=`Confermare ${action} del referto selezionato? La cronologia sarà conservata.`;
      dialog.querySelector('[data-confirm]').onclick=()=>{dialog.close();execute();};dialog.showModal();
    }
  };
  root.querySelector('dialog [data-back]').onclick=()=>root.querySelector("dialog").close();
  const upload=root.querySelector('[data-reports="upload"]');
  upload.onsubmit=event=>{event.preventDefault();run(upload.querySelector("button"),async()=>{
    const row=controller.selected();if(!row?.versions?.length)throw new Error("Seleziona una versione.");
    const form=new FormData(upload);form.set("kind","CLINICAL");form.set("target_type","ReportVersion");form.set("target_public_id",row.versions.at(-1).public_id);
    await api.uploadDocument(form);upload.reset();await controller.load(row.public_id);
  });};
  store.subscribe(({session})=>{controller.clear();page=1;list.replaceChildren();detail.textContent="";editor.reset();root.hidden=!session||!store.hasCapability("report.read");render();});
  return controller;
}
