import { Component, computed, inject, OnInit, signal } from '@angular/core';

import { Api } from '../api';
import { Notes } from '../notes';
import { date, dollars, readForm, toCents, values, Work } from '../ui';

interface Todo {
  id: string;
  title: string;
  due: string;
  done: boolean;
}
interface Site {
  id: string;
  name: string;
  url: string;
  note: string;
}
interface Issue {
  id: string;
  problem: string;
  solution: string;
  cost_cents: number | null;
  keywords: string[];
  shared: boolean;
}
interface Vehicle {
  id: string;
  make: string;
  model: string;
  year: number;
  registration_due: string | null;
  registration_cost_cents: number | null;
  issues: Issue[];
}
interface Life {
  todos: Todo[];
  sites: Site[];
  vehicles: Vehicle[];
  saved: string[];
}
interface Eco {
  id: string;
  kind: 'material' | 'service' | 'transit';
  states: string[];
  name: string;
  detail: string;
  url: string;
}

const STATE_KEY = 'moodmap-state';
const STATES =
  'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(
    ' ',
  );

/** Money, car and green-living lists for travelers. Only their owner can see them. */
@Component({
  selector: 'app-life-page',
  imports: [Notes],
  templateUrl: './life-page.html',
  styles: `
    .done {
      color: var(--color-text-muted);
      text-decoration: line-through;
    }
    /* Sits in the gap under the row, so the row stays one line tall. */
    .note {
      position: relative;
    }
    .note small {
      position: absolute;
      top: 100%;
      line-height: 1.3;
      white-space: nowrap;
    }
  `,
})
export class LifePage implements OnInit {
  private readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly date = date;
  protected readonly dollars = dollars;
  protected readonly states = STATES;
  protected readonly state = signal(readState());
  protected readonly life = signal<Life | null>(null);
  protected readonly eco = signal<Eco[]>([]);
  protected readonly solved = signal<{ car: string; found: string[][] } | null>(null);
  protected readonly ecoGroups = computed(() =>
    [
      { kind: 'material', title: 'Eco materials' },
      { kind: 'service', title: 'Free services' },
      { kind: 'transit', title: 'Free transportation' },
    ].map((group) => ({ ...group, rows: this.eco().filter((row) => row.kind === group.kind) })),
  );

  ngOnInit(): void {
    void this.work.run(async () => {
      await Promise.all([this.send('GET', '/api/life'), this.loadEco()]);
    });
  }

  protected async add(event: Event, list: 'todos' | 'sites'): Promise<void> {
    const form = event.target as HTMLFormElement;
    const body = values(readForm(event));
    if (await this.work.run(() => this.send('POST', `/api/life/${list}`, body))) {
      form.reset();
    }
  }

  protected toggle(todo: Todo): void {
    void this.work.run(() =>
      this.send('PUT', `/api/life/todos/${todo.id}`, { title: todo.title, due: todo.due, done: !todo.done }),
    );
  }

  protected remove(list: 'todos' | 'sites' | 'vehicles' | 'issues', id: string): void {
    void this.work.run(() => this.send('DELETE', `/api/life/${list}/${id}`));
  }

  protected async saveVehicle(event: Event, id = ''): Promise<void> {
    const form = event.target as HTMLFormElement;
    const { make, model, year, due, cost } = values(readForm(event));
    const body = {
      make,
      model,
      year: Number(year),
      registration_due: due || null,
      registration_cost_cents: cost ? toCents(cost) : null,
    };
    const saved = await this.work.run(
      () => this.send(id ? 'PUT' : 'POST', `/api/life/vehicles${id ? '/' + id : ''}`, body),
      'Car saved.',
    );
    if (saved && !id) {
      form.reset();
    }
  }

  protected async addIssue(event: Event, car: Vehicle): Promise<void> {
    const form = event.target as HTMLFormElement;
    const { problem, solution, cost, keywords, shared } = values(readForm(event));
    const body = {
      problem,
      solution,
      cost_cents: cost ? toCents(cost) : null,
      keywords: keywords.split(/[\s,]+/).filter(Boolean),
      shared: shared === 'on',
    };
    if (await this.work.run(() => this.send('POST', `/api/life/vehicles/${car.id}/issues`, body), 'Problem saved.')) {
      form.reset();
    }
  }

  protected search(event: Event, car: Vehicle): void {
    const { words } = values(readForm(event));
    void this.work.run(async () => {
      const { solved } = await this.api.request<{ solved: string[][] }>('POST', '/api/life/car-search', {
        make: car.make,
        model: car.model,
        words,
      });
      this.solved.set({ car: car.id, found: solved });
    });
  }

  protected pickState(event: Event): void {
    this.state.set((event.target as HTMLSelectElement).value);
    try {
      localStorage.setItem(STATE_KEY, this.state());
    } catch {
      // Storage is blocked, so it's asked again next time.
    }
    void this.work.run(() => this.loadEco());
  }

  protected keep(row: Eco): void {
    const saved = this.life()?.saved.includes(row.id);
    void this.work.run(() => this.send(saved ? 'DELETE' : 'PUT', `/api/life/${saved ? 'saved-eco' : 'eco'}/${row.id}`));
  }

  private async loadEco(): Promise<void> {
    this.eco.set(await this.api.request<Eco[]>('GET', `/api/eco?state=${this.state()}`));
  }

  private async send(method: string, path: string, body?: object): Promise<void> {
    this.life.set(await this.api.request<Life>(method, path, body));
  }
}

function readState(): string {
  try {
    return localStorage.getItem(STATE_KEY) ?? '';
  } catch {
    return '';
  }
}
