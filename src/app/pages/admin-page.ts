import { Component, inject, OnInit, signal } from '@angular/core';

import { Api } from '../api';
import { Notes } from '../notes';
import { date, dollars, readForm, values, Work } from '../ui';

interface Row {
  id: string;
  title: string;
  detail: string;
  created_at: string | null;
}
interface AdminTicket {
  id: string;
  reason: string;
  status: 'open' | 'approved' | 'declined';
  reply: string;
  decided_by: string | null;
  created_at: string;
  number: number;
  title: string;
  cents: number;
  shop: string;
  shop_email: string;
}
interface Setting {
  key: string;
  label: string;
  help: string;
  secret: boolean;
  choices: string[];
  saved: boolean;
  value: string;
}
interface Settings {
  settings: Setting[];
  can_save: boolean;
  email_ready: boolean;
  jobs: { name: string; ran_at: string; ok: boolean; result: string }[];
  log: { action: string; target: string; created_at: string }[];
}

@Component({
  selector: 'app-admin-page',
  imports: [Notes],
  templateUrl: './admin-page.html',
})
export class AdminPage implements OnInit {
  private readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly settingsWork = new Work();
  protected readonly date = date;
  protected readonly dollars = dollars;
  protected readonly kinds = [
    { id: 'recommendations', label: 'Recommendations' },
    { id: 'users', label: 'Accounts' },
    { id: 'albums', label: 'Shared albums' },
    { id: 'photos', label: 'Photos' },
    { id: 'products', label: 'Products' },
    { id: 'orders', label: 'Orders' },
    { id: 'tasks', label: 'Garden tasks' },
    { id: 'reels', label: 'Reels' },
    { id: 'cars', label: 'Car fixes' },
    { id: 'eco', label: 'Sustainable list' },
  ];

  protected readonly kind = signal('recommendations');
  protected readonly query = signal('');
  protected readonly found = signal<{ total: number; rows: Row[] } | null>(null);
  protected readonly tickets = signal<AdminTicket[]>([]);
  protected readonly settings = signal<Settings | null>(null);
  protected readonly confirming = signal('');

  ngOnInit(): void {
    void this.work.run(() => this.search());
    void this.settingsWork.run(async () => {
      this.tickets.set(await this.api.request('GET', '/api/admin/tickets'));
      this.settings.set(await this.api.request('GET', '/api/admin/settings'));
    });
  }

  protected find(event: Event): void {
    const { kind, q } = values(readForm(event));
    this.kind.set(kind);
    this.query.set(q);
    void this.work.run(() => this.search());
  }

  protected remove(row: Row): void {
    void this.work.run(async () => {
      await this.api.request('DELETE', `/api/admin/list/${this.kind()}/${encodeURIComponent(row.id)}`);
      await this.search();
    }, 'Deleted.');
  }

  protected removeAllRecommendations(): void {
    void this.work.run(async () => {
      await this.api.request('DELETE', '/api/admin/recommendations');
      await this.search();
    }, 'All recommendations deleted.');
  }

  protected refund(row: Row): void {
    void this.work.run(async () => {
      await this.api.request('POST', `/api/admin/orders/${row.id}/refund`);
      await this.search();
    }, 'Refund started.');
  }

  protected decide(event: Event, ticket: AdminTicket): void {
    const approve = ((event as SubmitEvent).submitter as HTMLButtonElement).value === 'yes';
    const { reply = '' } = values(readForm(event));
    void this.settingsWork.run(
      async () => this.tickets.set(await this.api.request('POST', `/api/admin/tickets/${ticket.id}`, { approve, reply })),
      approve ? 'Refund approved.' : 'Request declined.',
    );
  }

  protected save(event: Event, setting: Setting): void {
    this.store(setting, String(readForm(event).get('value')));
  }

  protected store(setting: Setting, value: string): void {
    void this.settingsWork.run(
      async () => this.settings.set(await this.api.request('PUT', `/api/admin/settings/${setting.key}`, { value })),
      `${setting.label} ${value ? 'saved' : 'cleared'}.`,
    );
  }

  protected testEmail(): void {
    void this.settingsWork.run(() => this.api.request('POST', '/api/admin/test-email'), 'Test email sent to your address.');
  }

  protected setDefaultIcon(event: Event): void {
    const form = readForm(event);
    void this.settingsWork.run(() => this.api.request('POST', '/api/admin/default-icon', form), 'Default icon saved, and pets that use it were rebuilt.');
  }

  protected async addEco(event: Event): Promise<void> {
    const form = event.target as HTMLFormElement;
    const { states, ...entry } = values(readForm(event));
    const body = { ...entry, states: states.toUpperCase().split(/[\s,]+/).filter(Boolean) };
    if (await this.settingsWork.run(() => this.api.request('POST', '/api/admin/eco', body), 'Added to the sustainable list.')) {
      form.reset();
    }
  }

  private async search(): Promise<void> {
    this.confirming.set('');
    this.found.set(await this.api.request('GET', `/api/admin/list/${this.kind()}?q=${encodeURIComponent(this.query())}`));
  }
}
