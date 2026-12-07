"""F46 deterministic visual-regression gate for the Salus V2 frontend.

The gate renders real production ES modules with deterministic contract-shaped fixtures,
then compares Chromium screenshots against reviewed PNG baselines committed under
``tests_v2/visual_baselines/f46``.

Normal runs are fail-closed: missing baselines, baseline checksum drift, dimension drift,
or pixel drift above the reviewed tolerance fail the command. Baselines can only be
rewritten with the explicit two-part update acknowledgement documented in F46 evidence.

This environment cannot navigate loopback reliably, so this gate intentionally uses
``page.set_content`` plus Blob-loaded production modules rather than claiming a live
backend E2E run. API behavior is covered by the existing backend/frontend regressions.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

try:
    from PIL import Image, ImageChops, ImageStat
except ImportError as exc:  # pragma: no cover - operational guard
    raise SystemExit(
        "F46 requires Pillow. Install the pinned visual tooling from requirements.visual.txt."
    ) from exc

try:
    from playwright.sync_api import Browser, Page, sync_playwright
except ImportError as exc:  # pragma: no cover - operational guard
    raise SystemExit(
        "F46 requires Playwright. Install the pinned visual tooling from requirements.visual.txt."
    ) from exc


ROOT = Path(__file__).resolve().parents[1]
BASELINE_ROOT = ROOT / "tests_v2" / "visual_baselines" / "f46"
MANIFEST_PATH = BASELINE_ROOT / "manifest.json"
DEFAULT_ARTIFACT_ROOT = ROOT / "build" / "visual-regression" / "f46"
ACKNOWLEDGEMENT = "F46_VISUAL_CHANGE_REVIEWED"
FIXED_NOW = "2026-09-17T08:30:00+02:00"
TIMEZONE = "Europe/Rome"
LOCALE = "it-IT"
# Renderer 2 (C03.1 tooling fix): the stylesheet list follows frontend/v2/identity.css (the
# only stylesheet index.html loads), the module list is the import closure of the scenario
# entry modules, and local url(/assets/...) fonts are inlined. Renderer-1 baselines predate
# premium.css/mobile-workflows.css; re-baselining stays a separate, acknowledged decision.
RENDERER_VERSION = 2
PIXEL_DELTA_THRESHOLD = 24
MAX_DIFF_RATIO = 0.0002

ENTRY_MODULES = ("shells.mjs", "patient-pages.mjs", "workflow-pages.mjs", "doctor-pages.mjs")
_STATIC_IMPORT = re.compile(r"""(?:from\s+|import\s*)(["'])\./([^"']+)\1""")
_CSS_IMPORT = re.compile(r"""@import\s+url\(\s*["']?/([^"')]+)["']?\s*\)""")
_CSS_ASSET_URL = re.compile(r"""url\(\s*["']?/(assets/[^"')]+)["']?\s*\)""")
_ASSET_MIME = {".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml"}


def stylesheet_files(root: Path) -> tuple[str, ...]:
    """The production cascade: identity.css @import order, nothing else."""
    imports = _CSS_IMPORT.findall((root / "frontend/v2/identity.css").read_text(encoding="utf-8"))
    if not imports:
        raise SystemExit("frontend/v2/identity.css declares no @import; F46 cannot mirror the production cascade.")
    return tuple(f"frontend/v2/{relative}" for relative in imports)


def module_files(root: Path) -> tuple[str, ...]:
    """Dependency-first closure of the relative static imports of ENTRY_MODULES."""
    js_root = root / "frontend" / "v2" / "js"
    ordered: list[str] = []
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in ordered:
            return
        if name in visiting:
            raise SystemExit(f"F46 module import cycle through {name}")
        visiting.add(name)
        for _, dependency in _STATIC_IMPORT.findall((js_root / name).read_text(encoding="utf-8")):
            visit(dependency)
        visiting.discard(name)
        ordered.append(name)

    for entry in ENTRY_MODULES:
        visit(entry)
    return tuple(ordered)


CSS_FILES = stylesheet_files(ROOT)
MODULE_FILES = module_files(ROOT)


@dataclass(frozen=True)
class Viewport:
    name: str
    width: int
    height: int


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    route: str
    ready_selector: str


VIEWPORTS = (
    Viewport("desktop", 1440, 900),
    Viewport("tablet", 768, 1024),
    Viewport("mobile", 390, 844),
)
SCENARIOS = (
    Scenario("patient-home", "Patient Home", "/app/patient/home", ".patient-home-row"),
    Scenario("reception-agenda", "Reception Agenda", "/app/reception/agenda", ".reception-table--agenda tbody tr:nth-child(3)"),
    Scenario("doctor-encounter", "Doctor Encounter", "/app/doctor/encounters/enc-1", ".doctor-report-summary .button"),
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_digest(root: Path = ROOT) -> str:
    digest = hashlib.sha256()
    for relative in (*CSS_FILES, *(f"frontend/v2/js/{name}" for name in MODULE_FILES)):
        path = root / relative
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def browser_executable(playwright) -> str:
    configured = os.environ.get("SALUS_BROWSER_EXECUTABLE")
    if configured:
        path = Path(configured)
        if not path.exists():
            raise SystemExit(f"SALUS_BROWSER_EXECUTABLE does not exist: {path}")
        return str(path)
    for candidate in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"):
        if Path(candidate).exists():
            return candidate
    managed = Path(playwright.chromium.executable_path)
    if managed.exists():
        return str(managed)
    raise SystemExit(
        "No Chromium executable found. Set SALUS_BROWSER_EXECUTABLE or install the Playwright Chromium browser."
    )


def shell_session(role: str) -> dict:
    if role == "PATIENT":
        return {
            "principal": {"display_name": "Mario Rossi", "email": "mario.rossi@salus.example"},
            "active_role": {"role_code": "PATIENT", "role_display_name": "Paziente"},
            "organization": {"name": "Poliambulatorio Salus"},
        }
    if role == "RECEPTION":
        return {
            "principal": {"display_name": "Laura Rossi", "email": "laura.rossi@salus.example"},
            "active_role": {"role_code": "RECEPTION", "role_display_name": "Reception"},
            "organization": {"name": "Centro Salus"},
            "location": {"name": "Centro Salus"},
        }
    return {
        "principal": {"display_name": "Luca Bianchi", "email": "luca.bianchi@salus.example"},
        "active_role": {"role_code": "DOCTOR", "role_display_name": "Medico"},
        "organization": {"name": "Centro Salus"},
        "location": {"name": "Centro Salus"},
    }


def inline_assets(css: str, root: Path) -> str:
    """set_content pages have no origin: inline local asset URLs so fonts render as in nginx."""
    def replace(match: re.Match) -> str:
        path = root / "frontend" / "v2" / match.group(1)
        mime = _ASSET_MIME.get(path.suffix)
        if not mime or not path.is_file():
            return match.group(0)
        return f'url("data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}")'
    return _CSS_ASSET_URL.sub(replace, css)


def renderer_assets(root: Path = ROOT) -> tuple[str, dict[str, str], str]:
    css = inline_assets("\n".join((root / relative).read_text(encoding="utf-8") for relative in CSS_FILES), root)
    js_root = root / "frontend" / "v2" / "js"
    sources = {name: (js_root / name).read_text(encoding="utf-8") for name in MODULE_FILES}
    mark = base64.b64encode((root / "frontend/v2/assets/brand/salus-mark.svg").read_bytes()).decode()
    return css, sources, mark


BUILD_MODULE_URLS = r"""({sources,order}) => {
  const urls = {};
  const re = /(from\s+|import\s*)(["'])(\.\/([^"']+))\2/g;
  for (const name of order) {
    let src = sources[name];
    src = src.replace(re, (all, prefix, quote, spec, dep) => {
      if (!urls[dep]) throw new Error(`Dependency ${dep} for ${name} not ready`);
      return `${prefix}${quote}${urls[dep]}${quote}`;
    });
    urls[name] = URL.createObjectURL(new Blob([src], {type: 'text/javascript'}));
  }
  return urls;
}"""


RENDER_SCENARIO = r"""async ({kind,urls,mark,sessions}) => {
  const shells = await import(urls['shells.mjs']);
  const store = {hasCapability: () => true};
  const commonApi = {listNotifications: async () => ({payload:{items:[],page:1,page_size:25,total:0,links:{}}})};
  let content, shell;
  if (kind === 'patient-home') {
    const mod = await import(urls['patient-pages.mjs']);
    const appt = {public_id:'appt-1',status:'BOOKED',service_name:'Visita cardiologica',service_public_id:'svc-cardio',location_public_id:'loc-centro',practitioner_public_id:'prac-luca',starts_at:'2026-09-22T09:30:00+02:00'};
    const scheduling = {listAll: async () => [appt], load: async () => appt, cancel: async () => {}};
    const portal = {loadProfile: async () => ({first_name:'Mario',last_name:'Rossi',date_of_birth:'1984-03-12',email:'mario.rossi@salus.example',phone:'+39 333 0000000'})};
    const api = {...commonApi,
      listReports: async () => ({payload:{items:[{public_id:'rep-1',status:'FINAL',report_type:'CARDIOLOGY',created_at:'2026-09-15T10:00:00+02:00'}]}}),
      listServices: async (page,size) => ({payload:{items:[{public_id:'svc-cardio',name:'Visita cardiologica'}],page,page_size:size,total:1,links:{}}}),
      listLocations: async (page,size) => ({payload:{items:[{public_id:'loc-centro',name:'Centro Salus',address:'Via Roma 24'}],page,page_size:size,total:1,links:{}}}),
      listPractitioners: async (page,size) => ({payload:{items:[{public_id:'prac-luca',first_name:'Luca',last_name:'Bianchi',specialty:'Cardiologia'}],page,page_size:size,total:1,links:{}}}),
    };
    content = mod.patientHome({scheduling,portal,api,store});
    shell = shells.patientShell({session:sessions.patient,store,api,signal:new AbortController().signal,path:'/app/patient/home',logout:()=>{},content});
  } else if (kind === 'reception-agenda') {
    const mod = await import(urls['workflow-pages.mjs']);
    const rows = [
      {public_id:'a1',patient_public_id:'p1',status:'BOOKED',service_name:'Visita cardiologica',service_public_id:'svc1',practitioner_public_id:'pr1',location_public_id:'loc1',room_name:'Stanza 1',starts_at:'2026-09-17T09:00:00+02:00'},
      {public_id:'a2',patient_public_id:'p2',status:'CHECKED_IN',service_name:'ECG',service_public_id:'svc2',practitioner_public_id:'pr1',location_public_id:'loc1',room_name:'Stanza 2',starts_at:'2026-09-17T09:30:00+02:00'},
      {public_id:'a3',patient_public_id:'p3',status:'BOOKED',service_name:'Visita dermatologica',service_public_id:'svc3',practitioner_public_id:'pr2',location_public_id:'loc1',room_name:'Stanza 3',starts_at:'2026-09-17T10:15:00+02:00'},
    ];
    const people = {
      p1:{public_id:'p1',first_name:'Mario',last_name:'Rossi',date_of_birth:'1984-03-12'},
      p2:{public_id:'p2',first_name:'Anna',last_name:'Verdi',date_of_birth:'1990-04-05'},
      p3:{public_id:'p3',first_name:'Luca',last_name:'Ferri',date_of_birth:'1978-10-08'},
    };
    // C03: the agenda reads the Reception agenda projection (patient embedded, ADR-043), not N+1 detail calls.
    const projection = rows.map(row => ({...row, version:1, late:null, ends_at:row.starts_at, patient:people[row.patient_public_id]}));
    const reception = {todayAgenda: async () => projection, todayAppointments: async () => rows, closureCount: async () => 0};
    const api = {...commonApi,
      getAppointment: async (id) => ({payload:{data:rows.find(row => row.public_id === id)}}),
      getPatient: async (id) => ({payload:{data:people[id]}}),
      listServices: async (page,size) => ({payload:{items:[{public_id:'svc1',name:'Visita cardiologica'},{public_id:'svc2',name:'ECG'},{public_id:'svc3',name:'Visita dermatologica'}],page,page_size:size,total:3,links:{}}}),
      listLocations: async (page,size) => ({payload:{items:[{public_id:'loc1',name:'Centro Salus'}],page,page_size:size,total:1,links:{}}}),
      listPractitioners: async (page,size) => ({payload:{items:[{public_id:'pr1',first_name:'Luca',last_name:'Bianchi'},{public_id:'pr2',first_name:'Elisa',last_name:'Riva'}],page,page_size:size,total:2,links:{}}}),
    };
    content = mod.receptionAgenda({reception,api});
    shell = shells.staffShell({session:sessions.reception,store,api,signal:new AbortController().signal,path:'/app/reception/agenda',logout:()=>{},content});
  } else {
    const mod = await import(urls['doctor-pages.mjs']);
    const encounter = {public_id:'enc-1',status:'IN_PROGRESS',patient:{public_id:'p1',display_name:'Mario Rossi',date_of_birth:'1984-03-12'},appointment:{service_name:'Visita cardiologica',starts_at:'2026-09-17T09:00:00+02:00'},location:{name:'Centro Salus'}};
    const dossier = {allergies:[{assertion:'PRESENT',status:'ACTIVE',display:'Penicillina'}],observations:[{display:'Pressione arteriosa',value_text:'120/80',unit_code:'mmHg',effective_at:'2026-09-17T08:50:00+02:00'},{display:'Frequenza cardiaca',value_numeric:72,unit_code:'bpm',effective_at:'2026-09-17T08:51:00+02:00'}],problems:[{display:'Ipertensione arteriosa',status:'ACTIVE'}],medications:[]};
    const headers = {get: () => 'W/"enc-1"'};
    const api = {...commonApi,getEncounter:async()=>({payload:{data:encounter},headers}),getDossier:async()=>dossier,listReports:async()=>({payload:{items:[]}}),completeEncounter:async()=>{},startEncounter:async()=>{}};
    content = mod.doctorEncounterPage({api,id:'enc-1',section:'summary'});
    shell = shells.staffShell({session:sessions.doctor,store,api,signal:new AbortController().signal,path:'/app/doctor/encounters/enc-1',logout:()=>{},content});
  }
  document.querySelector('#app').replaceChildren(shell);
  document.querySelectorAll('.brand__mark').forEach(img => img.src='data:image/svg+xml;base64,'+mark);
  await new Promise(resolve => setTimeout(resolve, 100));
}"""


FREEZE_DATE = r"""fixedIso => {
  const RealDate = Date;
  const fixed = new RealDate(fixedIso).valueOf();
  class FixedDate extends RealDate {
    constructor(...args) { super(...(args.length ? args : [fixed])); }
    static now() { return fixed; }
  }
  window.Date = FixedDate;
}"""


SCREENSHOT_STYLE = """
html { scroll-behavior: auto !important; }
*, *::before, *::after {
  caret-color: transparent !important;
  animation-delay: 0s !important;
  transition-delay: 0s !important;
}
"""


def html_document(css: str) -> str:
    return (
        "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<style>{css}</style></head><body><div id='app'></div></body></html>"
    )


def render_case(page: Page, scenario: Scenario, *, sources: dict[str, str], mark: str) -> None:
    page.evaluate(FREEZE_DATE, FIXED_NOW)
    urls = page.evaluate(BUILD_MODULE_URLS, {"sources": sources, "order": list(MODULE_FILES)})
    page.evaluate(
        RENDER_SCENARIO,
        {
            "kind": scenario.key,
            "urls": urls,
            "mark": mark,
            "sessions": {
                "patient": shell_session("PATIENT"),
                "reception": shell_session("RECEPTION"),
                "doctor": shell_session("DOCTOR"),
            },
        },
    )
    page.wait_for_selector(scenario.ready_selector)
    page.evaluate("() => document.fonts?.ready")
    page.wait_for_timeout(30)


def baseline_name(scenario: Scenario, viewport: Viewport) -> str:
    return f"{scenario.key}__{viewport.name}-{viewport.width}x{viewport.height}.png"


def all_cases() -> Iterable[tuple[Scenario, Viewport]]:
    for scenario in SCENARIOS:
        for viewport in VIEWPORTS:
            yield scenario, viewport


def render_all(browser: Browser, artifact_root: Path, root: Path = ROOT) -> tuple[dict[str, Path], str]:
    css, sources, mark = renderer_assets(root)
    html = html_document(css)
    rendered: dict[str, Path] = {}
    browser_version = browser.version
    actual_root = artifact_root / "actual"
    actual_root.mkdir(parents=True, exist_ok=True)
    for scenario, viewport in all_cases():
        context = browser.new_context(
            viewport={"width": viewport.width, "height": viewport.height},
            device_scale_factor=1,
            timezone_id=TIMEZONE,
            locale=LOCALE,
            color_scheme="light",
            reduced_motion="reduce",
        )
        page = context.new_page()
        page.set_content(html, wait_until="load")
        render_case(page, scenario, sources=sources, mark=mark)
        target = actual_root / baseline_name(scenario, viewport)
        page.screenshot(
            path=str(target),
            full_page=False,
            animations="disabled",
            scale="css",
            style=SCREENSHOT_STYLE,
        )
        rendered[target.name] = target
        context.close()
        print(f"CAPTURE {scenario.key}/{viewport.name}: {viewport.width}x{viewport.height}")
    return rendered, browser_version


def threshold_mask(diff: Image.Image, threshold: int) -> Image.Image:
    rgba = diff.convert("RGBA")
    channels = rgba.split()[:3]
    masks = [channel.point(lambda value, t=threshold: 255 if value > t else 0) for channel in channels]
    combined = ImageChops.lighter(masks[0], masks[1])
    return ImageChops.lighter(combined, masks[2])


def write_failure_images(expected: Image.Image, actual: Image.Image, mask: Image.Image, stem: str, artifact_root: Path) -> dict[str, str]:
    failure_root = artifact_root / "failures"
    failure_root.mkdir(parents=True, exist_ok=True)
    expected_path = failure_root / f"{stem}.expected.png"
    actual_path = failure_root / f"{stem}.actual.png"
    diff_path = failure_root / f"{stem}.diff.png"
    comparison_path = failure_root / f"{stem}.comparison.png"
    expected.save(expected_path)
    actual.save(actual_path)
    red = Image.new("RGBA", expected.size, (220, 32, 32, 255))
    base = expected.convert("RGBA").convert("L").convert("RGBA")
    overlay = Image.composite(red, base, mask)
    overlay.save(diff_path)
    canvas = Image.new("RGBA", (expected.width * 3, expected.height), (255, 255, 255, 255))
    canvas.paste(expected.convert("RGBA"), (0, 0))
    canvas.paste(actual.convert("RGBA"), (expected.width, 0))
    canvas.paste(overlay, (expected.width * 2, 0))
    canvas.save(comparison_path)
    return {
        "expected": str(expected_path.relative_to(ROOT)),
        "actual": str(actual_path.relative_to(ROOT)),
        "diff": str(diff_path.relative_to(ROOT)),
        "comparison": str(comparison_path.relative_to(ROOT)),
    }


def compare_png(expected_path: Path, actual_path: Path, *, artifact_root: Path) -> dict:
    expected = Image.open(expected_path).convert("RGBA")
    actual = Image.open(actual_path).convert("RGBA")
    result = {
        "baseline": str(expected_path.relative_to(ROOT)),
        "actual": str(actual_path.relative_to(ROOT)),
        "expected_size": list(expected.size),
        "actual_size": list(actual.size),
        "pixel_delta_threshold": PIXEL_DELTA_THRESHOLD,
        "max_diff_ratio": MAX_DIFF_RATIO,
    }
    if expected.size != actual.size:
        failure_root = artifact_root / "failures"
        failure_root.mkdir(parents=True, exist_ok=True)
        expected_copy = failure_root / f"{actual_path.stem}.expected.png"
        actual_copy = failure_root / f"{actual_path.stem}.actual.png"
        comparison_path = failure_root / f"{actual_path.stem}.comparison.png"
        expected.save(expected_copy)
        actual.save(actual_copy)
        width = expected.width + actual.width
        height = max(expected.height, actual.height)
        canvas = Image.new("RGBA", (width, height), (255, 255, 255, 255))
        canvas.paste(expected, (0, 0))
        canvas.paste(actual, (expected.width, 0))
        canvas.save(comparison_path)
        result.update({
            "status": "FAIL",
            "reason": "dimension-drift",
            "diff_pixels": None,
            "diff_ratio": 1.0,
            "artifacts": {
                "expected": str(expected_copy.relative_to(ROOT)),
                "actual": str(actual_copy.relative_to(ROOT)),
                "comparison": str(comparison_path.relative_to(ROOT)),
            },
        })
        return result
    raw_diff = ImageChops.difference(expected, actual)
    mask = threshold_mask(raw_diff, PIXEL_DELTA_THRESHOLD)
    histogram = mask.histogram()
    changed = histogram[255]
    total = expected.width * expected.height
    ratio = changed / total if total else 0.0
    mean_delta = sum(ImageStat.Stat(raw_diff.convert("RGB")).mean) / 3
    status = "PASS" if ratio <= MAX_DIFF_RATIO else "FAIL"
    result.update({
        "status": status,
        "reason": None if status == "PASS" else "pixel-drift",
        "diff_pixels": changed,
        "total_pixels": total,
        "diff_ratio": ratio,
        "mean_channel_delta": mean_delta,
    })
    if status == "FAIL":
        result["artifacts"] = write_failure_images(expected, actual, mask, actual_path.stem, artifact_root)
    return result


def current_environment(browser_version: str, executable: str) -> dict:
    try:
        playwright_version = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:  # pragma: no cover
        playwright_version = "unknown"
    return {
        "browser": browser_version,
        "browser_executable": Path(executable).name,
        "playwright": playwright_version,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "locale": LOCALE,
        "timezone": TIMEZONE,
        "device_scale_factor": 1,
        "color_scheme": "light",
        "reduced_motion": "reduce",
    }


def build_manifest(rendered: dict[str, Path], environment: dict) -> dict:
    cases = []
    for scenario, viewport in all_cases():
        name = baseline_name(scenario, viewport)
        baseline = BASELINE_ROOT / name
        with Image.open(baseline) as image:
            dimensions = [image.width, image.height]
        cases.append({
            "id": f"{scenario.key}/{viewport.name}",
            "scenario": scenario.key,
            "label": scenario.label,
            "route": scenario.route,
            "viewport": asdict(viewport),
            "baseline": name,
            "sha256": sha256_file(baseline),
            "dimensions": dimensions,
        })
    return {
        "schema_version": 1,
        "phase": "F46",
        "renderer_version": RENDERER_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "fixed_now": FIXED_NOW,
        "source_digest": source_digest(),
        "policy": {
            "pixel_delta_threshold": PIXEL_DELTA_THRESHOLD,
            "max_diff_ratio": MAX_DIFF_RATIO,
            "animations": "disabled",
            "screenshot_scale": "css",
            "full_page": False,
            "baseline_updates_require_acknowledgement": ACKNOWLEDGEMENT,
        },
        "environment": environment,
        "cases": cases,
    }


def update_baselines(rendered: dict[str, Path], environment: dict) -> dict:
    BASELINE_ROOT.mkdir(parents=True, exist_ok=True)
    for name, actual in rendered.items():
        shutil.copy2(actual, BASELINE_ROOT / name)
    manifest = build_manifest(rendered, environment)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def load_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        raise SystemExit("F46 visual baseline manifest is missing; normal runs never create baselines.")
    document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if document.get("phase") != "F46" or document.get("schema_version") != 1:
        raise SystemExit("Unsupported or invalid F46 visual baseline manifest.")
    return document


def verify_manifest_integrity(manifest: dict) -> list[str]:
    errors: list[str] = []
    expected_names = {baseline_name(scenario, viewport) for scenario, viewport in all_cases()}
    manifest_names = {case.get("baseline") for case in manifest.get("cases", [])}
    disk_names = {path.name for path in BASELINE_ROOT.glob("*.png")}
    if manifest_names != expected_names:
        errors.append(f"baseline inventory drift: manifest={sorted(manifest_names)} expected={sorted(expected_names)}")
    if disk_names != expected_names:
        errors.append(f"baseline directory drift: disk={sorted(disk_names)} expected={sorted(expected_names)}")
    policy = manifest.get("policy", {})
    if policy.get("pixel_delta_threshold") != PIXEL_DELTA_THRESHOLD:
        errors.append("manifest pixel threshold differs from runner policy")
    if policy.get("max_diff_ratio") != MAX_DIFF_RATIO:
        errors.append("manifest diff-ratio threshold differs from runner policy")
    if policy.get("baseline_updates_require_acknowledgement") != ACKNOWLEDGEMENT:
        errors.append("manifest baseline-update acknowledgement differs from runner policy")
    for case in manifest.get("cases", []):
        path = BASELINE_ROOT / case["baseline"]
        if not path.exists():
            errors.append(f"missing baseline: {case['baseline']}")
            continue
        observed = sha256_file(path)
        if observed != case.get("sha256"):
            errors.append(f"baseline checksum drift: {case['baseline']}")
    return errors


def browser_major(value: str) -> str | None:
    match = re.search(r"(\d+)\.", value or "")
    return match.group(1) if match else None


def environment_drift(expected: dict, actual: dict) -> list[str]:
    warnings = []
    expected_major = browser_major(expected.get("browser", ""))
    actual_major = browser_major(actual.get("browser", ""))
    if expected_major and actual_major and expected_major != actual_major:
        warnings.append(f"browser major changed {expected_major} -> {actual_major}")
    for key in ("playwright", "os", "machine"):
        if expected.get(key) and actual.get(key) and expected[key] != actual[key]:
            warnings.append(f"{key} changed {expected[key]!r} -> {actual[key]!r}")
    return warnings


def write_report(artifact_root: Path, report: dict) -> Path:
    artifact_root.mkdir(parents=True, exist_ok=True)
    path = artifact_root / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the F46 deterministic visual-regression gate.")
    parser.add_argument("--artifact-dir", type=Path, default=DEFAULT_ARTIFACT_ROOT, help="Actual/diff/report output directory.")
    parser.add_argument("--update-baselines", action="store_true", help="Rewrite reviewed baselines from the current production-module render.")
    parser.add_argument("--acknowledge-visual-change", default="", help=f"Required with --update-baselines; value must be {ACKNOWLEDGEMENT}.")
    parser.add_argument("--strict-environment", action="store_true", help="Fail when browser/Playwright/OS fingerprint differs from the baseline environment.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    artifact_root = args.artifact_dir.resolve()
    if artifact_root.exists():
        shutil.rmtree(artifact_root)
    artifact_root.mkdir(parents=True, exist_ok=True)

    if args.update_baselines and args.acknowledge_visual_change != ACKNOWLEDGEMENT:
        print(
            "F46 refuses to rewrite baselines without explicit review acknowledgement.\n"
            f"Re-run with: --update-baselines --acknowledge-visual-change {ACKNOWLEDGEMENT}",
            file=sys.stderr,
        )
        return 2

    manifest = None if args.update_baselines else load_manifest()
    integrity_errors = [] if args.update_baselines else verify_manifest_integrity(manifest)
    if integrity_errors:
        report = {"status": "FAIL", "phase": "F46", "integrity_errors": integrity_errors, "cases": []}
        report_path = write_report(artifact_root, report)
        print("F46 visual regression gate FAILED before rendering:", file=sys.stderr)
        for error in integrity_errors:
            print(f"- {error}", file=sys.stderr)
        print(f"Report: {report_path}", file=sys.stderr)
        return 1

    with sync_playwright() as playwright:
        executable = browser_executable(playwright)
        browser = playwright.chromium.launch(executable_path=executable, headless=True, args=["--no-sandbox"])
        try:
            rendered, browser_version = render_all(browser, artifact_root)
            environment = current_environment(browser_version, executable)
        finally:
            browser.close()

    if args.update_baselines:
        manifest = update_baselines(rendered, environment)
        report = {
            "status": "UPDATED",
            "phase": "F46",
            "baseline_root": str(BASELINE_ROOT.relative_to(ROOT)),
            "cases": len(manifest["cases"]),
            "environment": environment,
            "source_digest": manifest["source_digest"],
        }
        report_path = write_report(artifact_root, report)
        print(f"F46 baselines UPDATED: {len(manifest['cases'])} reviewed cases")
        print(f"Manifest: {MANIFEST_PATH.relative_to(ROOT)}")
        print(f"Report: {report_path.relative_to(ROOT)}")
        return 0

    drift = environment_drift(manifest.get("environment", {}), environment)
    if drift:
        print("F46 environment drift detected:")
        for item in drift:
            print(f"- {item}")
        if args.strict_environment:
            report = {
                "status": "FAIL",
                "phase": "F46",
                "reason": "environment-drift",
                "environment_drift": drift,
                "expected_environment": manifest.get("environment", {}),
                "actual_environment": environment,
                "cases": [],
            }
            report_path = write_report(artifact_root, report)
            print(f"F46 visual regression gate FAILED (strict environment). Report: {report_path}", file=sys.stderr)
            return 1

    results = []
    for scenario, viewport in all_cases():
        name = baseline_name(scenario, viewport)
        result = compare_png(BASELINE_ROOT / name, rendered[name], artifact_root=artifact_root)
        result.update({"id": f"{scenario.key}/{viewport.name}", "scenario": scenario.key, "viewport": asdict(viewport)})
        results.append(result)
        print(
            f"{result['status']} {result['id']}: diff_pixels={result.get('diff_pixels')} "
            f"ratio={result.get('diff_ratio', 0):.6%}"
        )

    failures = [result for result in results if result["status"] != "PASS"]
    report = {
        "status": "FAIL" if failures else "PASS",
        "phase": "F46",
        "policy": manifest.get("policy"),
        "source_digest": source_digest(),
        "baseline_source_digest": manifest.get("source_digest"),
        "environment_drift": drift,
        "expected_environment": manifest.get("environment", {}),
        "actual_environment": environment,
        "cases": results,
    }
    report_path = write_report(artifact_root, report)
    if failures:
        print(f"F46 visual regression gate FAILED: {len(failures)}/{len(results)} cases drifted", file=sys.stderr)
        print(f"Failure artifacts: {artifact_root / 'failures'}", file=sys.stderr)
        print(f"Report: {report_path}", file=sys.stderr)
        return 1
    print(f"F46 visual regression gate PASS: {len(results)} cases, threshold <= {MAX_DIFF_RATIO:.4%}")
    print(f"Report: {report_path.relative_to(ROOT) if report_path.is_relative_to(ROOT) else report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
