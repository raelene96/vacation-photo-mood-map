import { AmbientLight, Box3, DirectionalLight, Group, Object3D, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

import { Mood } from './models';

/** How each mood moves: walking speed, hop height, sway, and how often it stops for a while. */
const MOTION: Record<Mood, { speed: number; hop: number; sway: number; rest: number }> = {
  calm: { speed: 22, hop: 0.02, sway: 0.04, rest: 0.6 },
  awe: { speed: 20, hop: 0.03, sway: 0.05, rest: 0.55 },
  playful: { speed: 55, hop: 0.3, sway: 0.12, rest: 0.15 },
  reflective: { speed: 14, hop: 0.01, sway: 0.08, rest: 0.45 },
  textured: { speed: 26, hop: 0.03, sway: 0.03, rest: 0.4 },
  surreal: { speed: 18, hop: 0.22, sway: 0.18, rest: 0.2 },
};

const SIZE = 132;

/** Draws the pet's 3D model and moves its button along the bottom of the window. */
export class PetScene {
  private readonly renderer: WebGLRenderer;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(30, 1, 0.1, 20);
  private readonly holder = new Group();
  private limbs: Record<string, Object3D> = {};
  private round = true;
  private frame = 0;
  private last = 0;
  private time = 0;
  private x = 0;
  private direction = 1;
  private resting = 0;
  private facing = 0;
  private roll = 0;
  private loads = 0;

  mood: Mood = 'calm';
  paused = false;

  constructor(
    canvas: HTMLCanvasElement,
    private readonly place: (x: number) => void,
    private readonly still: boolean,
  ) {
    this.renderer = new WebGLRenderer({ canvas, alpha: true, antialias: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setSize(SIZE, SIZE, false);
    const sun = new DirectionalLight(0xffffff, 2.2);
    sun.position.set(2, 3, 4);
    this.scene.add(new AmbientLight(0xffffff, 1.5), sun, this.holder);
    this.camera.position.set(0, 0.25, 5);
    this.camera.lookAt(0, 0.05, 0);
    this.x = Math.max(16, innerWidth - SIZE - 24);
    this.place(this.x);
  }

  async load(model: ArrayBuffer): Promise<void> {
    const load = ++this.loads;
    const { scene } = await new GLTFLoader().parseAsync(model, '');
    if (load !== this.loads) {
      return; // a newer model was asked for meanwhile
    }
    const box = new Box3().setFromObject(scene);
    const size = box.getSize(new Vector3());
    const middle = box.getCenter(new Vector3());
    scene.position.sub(middle);
    const pivot = new Group();
    pivot.add(scene);
    pivot.scale.setScalar(1.8 / Math.max(size.x, size.y, size.z));
    cancelAnimationFrame(this.frame);
    this.holder.clear();
    this.limbs = {};
    this.holder.add(pivot);
    for (const name of ['arm_left', 'arm_right', 'leg_left', 'leg_right']) {
      const limb = scene.getObjectByName(name);
      if (limb) {
        this.limbs[name] = limb;
      }
    }
    this.round = !Object.keys(this.limbs).length;
    this.draw(0);
    if (!this.still) {
      this.frame = requestAnimationFrame(this.tick);
    }
  }

  stop(): void {
    cancelAnimationFrame(this.frame);
    this.scene.traverse((object) => {
      const mesh = object as { geometry?: { dispose(): void }; material?: { dispose(): void; map?: { dispose(): void } | null } };
      mesh.geometry?.dispose();
      mesh.material?.map?.dispose();
      mesh.material?.dispose();
    });
    this.renderer.dispose();
  }

  private readonly tick = (now: number): void => {
    this.frame = requestAnimationFrame(this.tick);
    const seconds = Math.min((now - (this.last || now)) / 1000, 0.05);
    this.last = now;
    if (!this.paused) {
      this.draw(seconds);
    }
  };

  private draw(seconds: number): void {
    const { speed, hop, sway, rest } = MOTION[this.mood];
    this.time += seconds;

    if (this.resting > 0) {
      this.resting -= seconds;
    } else if (seconds && Math.random() < seconds * rest * 0.4) {
      this.resting = 1.5 + Math.random() * 3.5;
    }
    const walking = !this.still && this.resting <= 0;
    if (walking) {
      const edge = Math.max(8, innerWidth - SIZE - 8);
      this.x += this.direction * speed * seconds;
      if (this.x < 8 || this.x > edge || Math.random() < seconds * 0.04) {
        this.direction = this.x < 8 ? 1 : this.x > edge ? -1 : -this.direction;
        this.x = Math.min(Math.max(this.x, 8), edge);
      }
      this.place(this.x);
    }

    // Turn towards where it's going, but keep enough of its face in view to recognise it.
    const turn = walking ? this.direction * 0.55 : Math.sin(this.time * 0.5) * 0.25;
    this.facing += (turn - this.facing) * Math.min(1, seconds * 3);
    const step = this.time * (3 + speed / 9);
    this.holder.rotation.set(0, this.facing, Math.sin(this.time * 1.4) * sway);
    this.holder.position.y = walking
      ? Math.abs(Math.sin(step)) * hop
      : Math.sin(this.time * 1.8) * (this.mood === 'surreal' ? 0.12 : 0.015);
    if (this.mood === 'awe' && !walking) {
      this.holder.rotation.x = -0.35; // looks up
    } else if (this.mood === 'textured' && !walking) {
      this.holder.rotation.x = 0.28 + Math.sin(this.time * 6) * 0.04; // sniffs the ground
    }

    if (this.round) {
      if (walking) {
        this.roll -= (this.direction * speed * seconds) / (SIZE * 0.3);
      } else {
        this.roll += (Math.round(this.roll / (Math.PI * 2)) * Math.PI * 2 - this.roll) * Math.min(1, seconds * 2);
      }
      this.holder.rotation.z = this.roll;
    } else {
      const swing = walking ? Math.sin(step) * 0.6 : Math.sin(this.time * 1.5) * 0.06;
      const wave = !walking && this.mood === 'playful' ? 1.1 + Math.sin(this.time * 7) * 0.4 : 0;
      this.pose('leg_left', swing, 0);
      this.pose('leg_right', -swing, 0);
      this.pose('arm_left', -swing, 0);
      this.pose('arm_right', swing, wave);
    }
    this.renderer.render(this.scene, this.camera);
  }

  private pose(name: string, swing: number, raise: number): void {
    this.limbs[name]?.rotation.set(swing, 0, raise);
  }
}
