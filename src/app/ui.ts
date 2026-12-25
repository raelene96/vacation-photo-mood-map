import { signal } from '@angular/core';

/** Tracks one form or button: whether it's busy, and what to tell the person. */
export class Work {
  readonly busy = signal(false);
  readonly error = signal('');
  readonly done = signal('');

  async run(action: () => Promise<unknown>, message = ''): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.error.set('');
    this.done.set('');
    try {
      await action();
      this.done.set(message);
      return true;
    } catch (error) {
      this.error.set((error as Error).message);
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}

/** Reads a submitted form by field name and stops the page from reloading. */
export function readForm(event: Event): FormData {
  event.preventDefault();
  return new FormData(event.target as HTMLFormElement);
}

export function values(form: FormData): Record<string, string> {
  return Object.fromEntries([...form].map(([key, value]) => [key, String(value).trim()]));
}

const DOLLARS = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

export const dollars = (cents: number): string => DOLLARS.format(cents / 100);
export const toCents = (value: string): number => Math.round(Number(value || 0) * 100);
export const date = (iso: string | null): string => (iso ? DATE.format(new Date(iso)) : '');

const LAMPORTS = 1_000_000_000;
export const sol = (lamports: number): string => `${+(lamports / LAMPORTS).toFixed(4)} SOL`;
export const toLamports = (value: number): number => Math.round(value * 400) * 2_500_000;
