import { Component, input } from '@angular/core';

import { ShopCard } from './album';

@Component({
  selector: 'app-shop-contact',
  template: `
    <address class="muted" data-testid="text-shop-contact">
      {{ shop().owner_name }}<br />
      {{ shop().address }}<br />
      <a [href]="'mailto:' + shop().email">{{ shop().email }}</a> · <a [href]="'tel:' + shop().phone">{{ shop().phone }}</a> ·
      <a [href]="shop().social_url" target="_blank" rel="noopener noreferrer">Social page</a>
    </address>
  `,
  styles: `
    address {
      font-style: normal;
      overflow-wrap: anywhere;
    }
  `,
})
export class ShopContact {
  readonly shop = input.required<ShopCard>();
}
