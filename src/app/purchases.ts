import { Component, inject, OnInit, signal } from '@angular/core';

import { Api } from './api';
import { Notes } from './notes';
import { Order, ORDER_WORDS } from './orders';
import { date, dollars, readForm, values, Work } from './ui';

/** What this person bought, in a small tab at the bottom of their gallery. */
@Component({
  selector: 'app-purchases',
  imports: [Notes],
  template: `
    <details class="fold" data-tour="purchases" data-testid="section-purchases">
      <summary data-testid="button-purchases">Your orders ({{ orders().length }})</summary>
      <div>
        <app-notes [work]="work" />
        <ul class="rows">
          @for (order of orders(); track order.id) {
            <li class="stack" data-testid="row-purchase">
              <div class="split">
                <span class="cluster">
                  <img class="thumb" [src]="api.src(order.image)" alt="" loading="lazy" />
                  <span>
                    <strong>{{ order.title }}</strong><br />
                    <span class="muted">#{{ order.number }}, {{ dollars(order.price_cents + order.shipping_cents) }} from <a [href]="'#shop=' + order.shop_slug">{{ order.shop_name }}</a></span>
                  </span>
                </span>
                <span class="pill" data-testid="text-order-status">{{ words[order.status] }}</span>
              </div>
              @if (order.status === 'paid') {
                <p class="muted">The shop has until {{ date(order.ship_by) }} to ship it, or you’re refunded automatically.</p>
              }
              @if (order.tracking_url) {
                <p class="muted"><a [href]="order.tracking_url" target="_blank" rel="noopener noreferrer">Track with {{ order.carrier }}</a> {{ order.tracking_status }}</p>
              }
              @for (ticket of order.tickets; track ticket.id) {
                <p class="message">Refund request {{ ticket.status }}: {{ ticket.reason }} {{ ticket.reply ? 'Reply: ' + ticket.reply : '' }}</p>
              }
              @if (asking() === order.id) {
                <form class="stack" (submit)="ask($event, order)">
                  <label class="field">What went wrong <textarea name="reason" required minlength="5" maxlength="1500" data-testid="input-ticket-reason"></textarea><small>This goes to the shop and the site admin.</small></label>
                  <div class="cluster">
                    <button class="btn btn--primary" [disabled]="work.busy()" data-testid="button-send-ticket">Ask for my money back</button>
                    <button type="button" class="link" (click)="asking.set('')">Cancel</button>
                  </div>
                </form>
              } @else {
                <div class="cluster">
                  @if (order.status === 'shipped' || order.status === 'delivered') {
                    <button type="button" class="btn" [disabled]="work.busy()" (click)="received(order)" data-testid="button-received">I received it</button>
                  }
                  @if (canAsk(order)) {
                    <button type="button" class="link" (click)="asking.set(order.id)" data-testid="button-ask-refund">Ask for my money back{{ order.dispute_deadline ? ' by ' + date(order.dispute_deadline) : '' }}</button>
                  }
                </div>
              }
            </li>
          } @empty {
            <li class="muted">Things you buy from shops show up here.</li>
          }
        </ul>
      </div>
    </details>
  `,
})
export class Purchases implements OnInit {
  protected readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly words = ORDER_WORDS;
  protected readonly date = date;
  protected readonly dollars = dollars;
  protected readonly orders = signal<Order[]>([]);
  protected readonly asking = signal('');

  ngOnInit(): void {
    void this.work.run(async () => this.orders.set(await this.api.request('GET', '/api/purchases')));
  }

  /** The refund window closes 5 days after delivery. A parcel that never arrives can be reported any time. */
  protected canAsk(order: Order): boolean {
    return (
      ['shipped', 'delivered', 'received'].includes(order.status) &&
      (!order.dispute_deadline || new Date(order.dispute_deadline) > new Date()) &&
      !order.tickets.length
    );
  }

  protected received(order: Order): void {
    void this.work.run(
      async () => this.orders.set(await this.api.request('POST', `/api/purchases/${order.id}/received`)),
      'Thanks for confirming.',
    );
  }

  protected ask(event: Event, order: Order): void {
    const body = values(readForm(event));
    void this.work.run(async () => {
      this.orders.set(await this.api.request('POST', `/api/purchases/${order.id}/ticket`, body));
      this.asking.set('');
    }, 'Your request was sent to the shop and the admin.');
  }
}
