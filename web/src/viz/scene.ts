import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { Line2 } from "three/examples/jsm/lines/Line2.js";
import { LineGeometry } from "three/examples/jsm/lines/LineGeometry.js";
import { LineMaterial } from "three/examples/jsm/lines/LineMaterial.js";
import type { Rep, SetAnalysis } from "@/contracts";
import {
  ghostTime, indexAt, jointsOf, parseColor, platesPerSide, referenceInClip, repSpan, sampleAt, speedMix, topSpeed, type Vec3,
} from "./math";

export type View = "side" | "front" | "angle";

// BlazePose landmark numbers
const L = { ear: 7, shoulder: 11, elbow: 13, wrist: 15, hip: 23, knee: 25, ankle: 27, heel: 29, toe: 31 };
const LIMBS: [number, number, number, number][] = [
  [L.shoulder, L.elbow, 0.045, 0.036], [L.elbow, L.wrist, 0.036, 0.026],
  [L.hip, L.knee, 0.073, 0.05], [L.knee, L.ankle, 0.05, 0.034],
  [L.heel, L.toe, 0.032, 0.026],
];
// IWF/IPF bar and competition disc dimensions in metres
const BAR_LENGTH = 2.2;
const SLEEVE_INNER = 0.655;
const DISC = {
  25: { color: "--plate-25", w: 0.027 }, 20: { color: "--plate-20", w: 0.022 }, 15: { color: "--plate-15", w: 0.02 }, 10: { color: "--plate-10", w: 0.018 },
  5: { color: "--plate-5", w: 0.02 }, 2.5: { color: "--plate-small", w: 0.016 }, 1.25: { color: "--plate-small", w: 0.013 },
} as const;
const DISC_SCALE: Record<number, number> = { 5: 0.5, 2.5: 0.42, 1.25: 0.36 };

const v3 = (p: Vec3) => new THREE.Vector3(p[0], p[1], p[2]);
const mid = (a: Vec3 | null | undefined, b: Vec3 | null | undefined) => (a && b ? v3(a).add(v3(b)).multiplyScalar(0.5) : null);

class Body {
  readonly group = new THREE.Group();
  private limbs: { mesh: THREE.Mesh; a: number; b: number }[] = [];
  private balls: { mesh: THREE.Mesh; j: number }[] = [];
  private torso: THREE.Mesh;
  private head: THREE.Mesh;
  private neck: THREE.Mesh;

  constructor(material: THREE.Material) {
    const add = (geo: THREE.BufferGeometry) => {
      const mesh = new THREE.Mesh(geo, material);
      this.group.add(mesh);
      return mesh;
    };
    for (const side of [0, 1]) {
      const radius = new Map<number, number>();
      for (const [a, b, ra, rb] of LIMBS) {
        this.limbs.push({ mesh: add(new THREE.CylinderGeometry(rb, ra, 1, 20, 1, true)), a: a + side, b: b + side });
        radius.set(a, Math.max(ra, radius.get(a) ?? 0));
        radius.set(b, Math.max(rb, radius.get(b) ?? 0));
      }
      for (const [j, r] of radius) this.balls.push({ mesh: add(new THREE.SphereGeometry(r, 20, 14)), j: j + side });
    }
    this.torso = add(new THREE.CapsuleGeometry(0.5, 1, 8, 28));
    this.neck = add(new THREE.CylinderGeometry(0.042, 0.05, 1, 16, 1, true));
    this.head = add(new THREE.SphereGeometry(0.098, 24, 18));
  }

  private span(mesh: THREE.Mesh, a: THREE.Vector3, b: THREE.Vector3) {
    const d = b.clone().sub(a);
    const len = d.length();
    mesh.visible = len > 1e-4;
    if (!mesh.visible) return;
    mesh.position.copy(a).addScaledVector(d, 0.5);
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.divideScalar(len));
    mesh.scale.set(1, len, 1);
  }

  pose(j: (Vec3 | null)[]) {
    for (const { mesh, a, b } of this.limbs) {
      const [p, q] = [j[a], j[b]];
      if (p && q) this.span(mesh, v3(p), v3(q));
      else mesh.visible = false;
    }
    for (const ball of this.balls) {
      const p = j[ball.j];
      ball.mesh.visible = !!p;
      if (p) ball.mesh.position.set(...p);
    }
    const shoulders = mid(j[L.shoulder], j[L.shoulder + 1]);
    const hips = mid(j[L.hip], j[L.hip + 1]);
    this.torso.visible = !!shoulders && !!hips;
    if (shoulders && hips) {
      const up = shoulders.clone().sub(hips);
      const len = up.length() || 1;
      up.divideScalar(len);
      const across = v3(j[L.shoulder]!).sub(v3(j[L.shoulder + 1]!));
      const width = Math.max(0.24, across.length());
      across.addScaledVector(up, -across.dot(up));
      if (across.lengthSq() < 1e-6) across.set(0, 0, 1);
      across.normalize();
      const depth = new THREE.Vector3().crossVectors(across, up);
      this.torso.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(across, up, depth));
      this.torso.position.copy(hips).addScaledVector(up, len / 2);
      this.torso.scale.set(width * 0.92, (len + 0.1) / 2, 0.2);
    }
    const ears = mid(j[L.ear], j[L.ear + 1]) ?? (j[0] ? v3(j[0]) : null);
    this.head.visible = !!ears;
    this.neck.visible = !!ears && !!shoulders;
    if (ears) this.head.position.copy(ears);
    if (ears && shoulders) this.span(this.neck, shoulders, ears);
  }
}

export class LiftScene {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(32, 1, 0.05, 50);
  private controls: OrbitControls;
  private body: Body;
  private ghost: Body | null = null;
  private bar = new THREE.Group();
  private ghostBar: THREE.Group | null = null;
  private bodyMat = new THREE.MeshStandardMaterial({ roughness: 0.62, metalness: 0 });
  private ghostMat = new THREE.MeshStandardMaterial({ roughness: 1, transparent: true, opacity: 0.32, depthWrite: false });
  private steel = new THREE.MeshStandardMaterial({ color: 0x9aa09e, roughness: 0.32, metalness: 0.7 });
  private plateMats: { mat: THREE.MeshStandardMaterial; token: string }[] = [];
  private grid: THREE.LineSegments;
  private deck: THREE.Mesh;
  private paths: { rep: Rep; line: Line2; frames: number[] }[] = [];
  private raf = 0;
  private anim = 0;
  private clock: number[];
  private center = new THREE.Vector3();
  private reach = 1.4;
  private view: View = "angle";
  private pair: { subject: Rep; reference: Rep } | null = null;
  private ro: ResizeObserver;
  private time = 0;
  private disposed = false;
  private readonly host: HTMLElement;
  private readonly analysis: SetAnalysis;

  constructor(host: HTMLElement, analysis: SetAnalysis, label: string) {
    this.host = host;
    this.analysis = analysis;
    const recon = analysis.reconstruction!;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio));
    const canvas = this.renderer.domElement;
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", label);
    host.appendChild(canvas);
    this.clock = recon.frames.map((f) => f.t);

    const lows: number[] = [];
    const box = new THREE.Box3();
    for (const f of recon.frames) {
      const seen = jointsOf(f).filter((p) => p != null);
      if (seen.length) lows.push(Math.min(...seen.map((p) => p[1])));
      for (const p of seen) box.expandByPoint(v3(p));
      if (f.bar) box.expandByPoint(v3(f.bar as Vec3));
    }
    if (box.isEmpty()) box.set(new THREE.Vector3(-0.5, 0, -0.5), new THREE.Vector3(0.5, 1.8, 0.5));
    // The feet are planted, so the typical lowest joint is the floor; single bad frames are not.
    lows.sort((a, b) => a - b);
    const floor = (lows[lows.length >> 1] ?? box.min.y) - 0.032;
    box.getCenter(this.center);
    this.reach = Math.max(0.85, (box.max.y - floor) / 2 + 0.16);
    this.center.y = floor + (box.max.y - floor) / 2;

    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x70756f, 1.9));
    const key = new THREE.DirectionalLight(0xffffff, 2.2);
    key.position.set(2.5, 4, 3.5);
    this.scene.add(key);

    // A 2.4 m platform with 20 cm squares, so distances in the view can be read off.
    const half = 1.2;
    const lines: number[] = [];
    for (let k = -6; k <= 6; k++) lines.push(k * 0.2, 0, -half, k * 0.2, 0, half, -half, 0, k * 0.2, half, 0, k * 0.2);
    const gridGeo = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(lines, 3));
    this.grid = new THREE.LineSegments(gridGeo, new THREE.LineBasicMaterial({ transparent: true, opacity: 0.55 }));
    this.grid.position.set(this.center.x, floor + 0.002, this.center.z);
    this.deck = new THREE.Mesh(new THREE.PlaneGeometry(half * 2, half * 2).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial());
    this.deck.position.set(this.center.x, floor, this.center.z);
    this.scene.add(this.deck, this.grid);

    this.body = new Body(this.bodyMat);
    this.scene.add(this.body.group);
    this.buildBar();
    this.buildPaths();

    const cmp = analysis.comparison;
    const subject = analysis.reps.find((r) => r.index === cmp?.subject_rep);
    const reference = referenceInClip(analysis);
    if (cmp && subject && reference) {
      this.pair = { subject, reference };
      this.ghost = new Body(this.ghostMat);
      this.ghostBar = this.buildGhostBar();
      this.ghost.group.visible = this.ghostBar.visible = false;
      this.scene.add(this.ghost.group, this.ghostBar);
    }

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = false;
    this.controls.enablePan = false;
    this.controls.enableZoom = false;
    this.controls.maxPolarAngle = Math.PI / 2 - 0.02;
    canvas.style.touchAction = "pan-y";
    this.controls.addEventListener("change", this.invalidate);
    canvas.addEventListener("keydown", this.onKey);

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.applyTheme();
    this.resize();
  }

  private buildBar() {
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.0145, 0.0145, SLEEVE_INNER * 2, 16).rotateX(Math.PI / 2), this.steel);
    this.bar.add(shaft);
    const diameter = this.analysis.calibration.plate_diameter_m ?? 0.45;
    const load = this.analysis.load_kg;
    const plates = load == null ? null : platesPerSide(load);
    for (const side of [-1, 1]) {
      const sleeveLen = BAR_LENGTH / 2 - SLEEVE_INNER;
      const sleeve = new THREE.Mesh(new THREE.CylinderGeometry(0.025, 0.025, sleeveLen, 20).rotateX(Math.PI / 2), this.steel);
      sleeve.position.z = side * (SLEEVE_INNER + sleeveLen / 2);
      this.bar.add(sleeve);
      let z = SLEEVE_INNER + 0.012;
      // Load unknown: one plain disc per side, sized to the measured plate and left uncoloured.
      const stack = plates ? plates.map((p) => ({ ...DISC[p as keyof typeof DISC], r: (diameter / 2) * (DISC_SCALE[p] ?? 1) })) : [{ color: "--ink-3", w: 0.03, r: diameter / 2 }];
      for (const disc of stack) {
        const mat = new THREE.MeshStandardMaterial({ roughness: 0.75 });
        this.plateMats.push({ mat, token: disc.color });
        const profile = [
          [0.026, -disc.w / 2], [disc.r * 0.32, -disc.w / 2], [disc.r * 0.36, -disc.w * 0.28], [disc.r * 0.84, -disc.w * 0.28], [disc.r * 0.88, -disc.w / 2], [disc.r - 0.004, -disc.w / 2],
          [disc.r, -disc.w / 2 + 0.004], [disc.r, disc.w / 2 - 0.004], [disc.r - 0.004, disc.w / 2], [disc.r * 0.88, disc.w / 2], [disc.r * 0.84, disc.w * 0.28], [disc.r * 0.36, disc.w * 0.28], [disc.r * 0.32, disc.w / 2], [0.026, disc.w / 2],
        ].map(([x, y]) => new THREE.Vector2(x, y));
        const mesh = new THREE.Mesh(new THREE.LatheGeometry(profile, 56).rotateX(Math.PI / 2), mat);
        mesh.position.z = side * (z + disc.w / 2);
        this.bar.add(mesh);
        z += disc.w + 0.002;
      }
    }
    this.scene.add(this.bar);
  }

  /** Outline of the bar in the reference rep: shaft and rims only, so it never hides the real one. */
  private buildGhostBar(): THREE.Group {
    const group = new THREE.Group();
    const r = (this.analysis.calibration.plate_diameter_m ?? 0.45) / 2;
    group.add(new THREE.Mesh(new THREE.CylinderGeometry(0.0145, 0.0145, SLEEVE_INNER * 2, 16).rotateX(Math.PI / 2), this.ghostMat));
    for (const side of [-1, 1]) {
      const rim = new THREE.Mesh(new THREE.TorusGeometry(r - 0.008, 0.008, 10, 64), this.ghostMat);
      rim.position.z = side * (SLEEVE_INNER + 0.03);
      group.add(rim);
    }
    return group;
  }

  private buildPaths() {
    const { frames } = this.analysis.reconstruction!;
    for (const rep of this.analysis.reps) {
      const idx: number[] = [];
      frames.forEach((f, i) => {
        if (f.bar && f.t >= rep.concentric.start_s && f.t <= rep.concentric.end_s) idx.push(i);
      });
      if (idx.length < 2) continue;
      const geo = new LineGeometry();
      // Drawn at the near end of the sleeve, where the camera saw the plate.
      geo.setPositions(idx.flatMap((i) => { const b = frames[i]!.bar as Vec3; return [b[0], b[1], b[2] + BAR_LENGTH / 2 + 0.01]; }));
      const line = new Line2(geo, new LineMaterial({ linewidth: 4, vertexColors: true, transparent: true }));
      this.paths.push({ rep, line, frames: idx });
      this.scene.add(line);
    }
  }

  applyTheme = () => {
    const css = getComputedStyle(this.host);
    const get = (name: string) => new THREE.Color(...(parseColor(css.getPropertyValue(name)).map((c) => c / 255) as Vec3)).convertSRGBToLinear();
    const dark = document.documentElement.dataset.theme === "dark";
    this.bodyMat.color = new THREE.Color(dark ? 0xd9ddd8 : 0x4a504c);
    this.ghostMat.color = get("--viz-ref");
    (this.grid.material as THREE.LineBasicMaterial).color = get("--rule-strong");
    (this.deck.material as THREE.MeshBasicMaterial).color = get(dark ? "--surface" : "--bg");
    for (const { mat, token } of this.plateMats) mat.color = get(token);
    const { trajectory: traj, reps } = this.analysis;
    const top = topSpeed(traj, reps);
    const slow = parseColor(css.getPropertyValue("--viz-slow"));
    const fast = parseColor(css.getPropertyValue("--viz-fast"));
    for (const { line, frames } of this.paths) {
      const colors = frames.flatMap((i) => {
        const v = top && traj.v_mps ? sampleAt(traj.t, traj.v_mps, this.clock[i]!) : null;
        const c = v == null || !top ? fast : speedMix(v, top, slow, fast);
        const lin = new THREE.Color(c[0] / 255, c[1] / 255, c[2] / 255).convertSRGBToLinear();
        return [lin.r, lin.g, lin.b];
      });
      (line.geometry as LineGeometry).setColors(colors);
    }
    this.invalidate();
  };

  setTime(time: number) {
    this.time = time;
    this.invalidate();
  }

  private place() {
    const recon = this.analysis.reconstruction!;
    const i = indexAt(this.clock, this.time);
    const frame = recon.frames[i];
    if (!frame) return;
    this.body.pose(jointsOf(frame));
    this.bar.visible = !!frame.bar;
    if (frame.bar) this.bar.position.set(...(frame.bar as Vec3));
    const active = this.paths.find((p) => this.time >= repSpan(p.rep).start && this.time <= repSpan(p.rep).end + 0.2);
    for (const p of this.paths) {
      const on = p === active;
      p.line.visible = on || !active;
      p.line.material.opacity = on ? 1 : 0.35;
      p.line.material.linewidth = on ? 5 : 2;
    }
    if (this.ghost && this.ghostBar && this.pair) {
      const at = ghostTime(this.time, this.pair.subject, this.pair.reference);
      const then = at == null ? null : recon.frames[indexAt(this.clock, at)]!;
      this.ghost.group.visible = !!then;
      this.ghostBar.visible = !!then?.bar;
      if (then) this.ghost.pose(jointsOf(then));
      if (then?.bar) this.ghostBar.position.set(...(then.bar as Vec3));
    }
  }

  setView(view: View, animate: boolean) {
    this.view = view;
    const dir = { side: new THREE.Vector3(0, 0.06, 1), front: new THREE.Vector3(1, 0.08, 0.001), angle: new THREE.Vector3(0.62, 0.26, 1) }[view].normalize();
    // Fit the lifter's height, and the bar's length whenever the camera can see it lengthwise.
    const fov = THREE.MathUtils.degToRad(this.camera.fov) / 2;
    const halfWidth = view === "side" ? 0.85 : view === "front" ? 1.2 : 1.3;
    const dist = Math.max(this.reach / Math.tan(fov), halfWidth / (Math.tan(fov) * this.camera.aspect)) + (view === "side" ? 0.9 : 0.6);
    const goal = this.center.clone().addScaledVector(dir, dist);
    cancelAnimationFrame(this.anim);
    this.controls.target.copy(this.center);
    if (!animate) {
      this.camera.position.copy(goal);
      this.controls.update();
      this.invalidate();
      return;
    }
    const from = this.camera.position.clone().sub(this.center);
    const to = goal.sub(this.center);
    const sa = new THREE.Spherical().setFromVector3(from);
    const sb = new THREE.Spherical().setFromVector3(to);
    const t0 = performance.now();
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / 380);
      const e = 1 - (1 - k) ** 3;
      const s = new THREE.Spherical(sa.radius + (sb.radius - sa.radius) * e, sa.phi + (sb.phi - sa.phi) * e, sa.theta + (sb.theta - sa.theta) * e);
      this.camera.position.setFromSpherical(s).add(this.center);
      this.controls.update();
      this.invalidate();
      if (k < 1) this.anim = requestAnimationFrame(step);
    };
    this.anim = requestAnimationFrame(step);
  }

  private onKey = (e: KeyboardEvent) => {
    const turn = { ArrowLeft: -0.12, ArrowRight: 0.12 }[e.key];
    if (turn == null) return;
    e.preventDefault();
    const s = new THREE.Spherical().setFromVector3(this.camera.position.clone().sub(this.center));
    s.theta += turn;
    this.camera.position.setFromSpherical(s).add(this.center);
    this.controls.update();
  };

  private resize() {
    const { clientWidth: w, clientHeight: h } = this.host;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.setView(this.view, false);
  }

  private invalidate = () => {
    if (this.raf || this.disposed) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      this.place();
      this.renderer.render(this.scene, this.camera);
    });
  };

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    cancelAnimationFrame(this.anim);
    this.ro.disconnect();
    this.controls.dispose();
    this.scene.traverse((o) => {
      const m = o as THREE.Mesh;
      m.geometry?.dispose();
      for (const mat of Array.isArray(m.material) ? m.material : m.material ? [m.material] : []) mat.dispose();
    });
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
  }
}

