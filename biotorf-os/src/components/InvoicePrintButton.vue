<script setup>
import { ref } from 'vue';
import { useDbStore } from '@/stores/db';
import { organizationApi } from '@/api/organizationClient';
import { escapeHtml, printHtml } from '@/utils/spreadsheet';
import { useFormatters } from '@/composables/useFormatters';

const props = defineProps({ invoice: { type: Object, required: true } });
const db = useDbStore();
const { money, day } = useFormatters();
const busy = ref(false);
const error = ref('');
const e = (value) => escapeHtml(value ?? '');

function requisites(party, bank = false) {
  const fields = [party.legalName || party.shortName || party.name, party.taxId && `ИНН ${party.taxId}`,
    party.legalAddress || party.address, party.phone, party.email];
  if (bank) fields.push(party.bankName, party.bankCode && `БИК ${party.bankCode}`,
    party.bankAccount && `Расчётный счёт ${party.bankAccount}`, party.correspondentAccount && `Корр. счёт ${party.correspondentAccount}`);
  return fields.filter(Boolean).map(e).join('<br>');
}

async function print() {
  if (busy.value) return;
  const popup = window.open('', '_blank', 'width=900,height=700');
  if (!popup) {
    error.value = 'Разрешите всплывающие окна для печати счёта.';
    return;
  }
  busy.value = true;
  error.value = '';
  try {
    const seller = await organizationApi.get();
    const invoice = props.invoice;
    const order = db.orderById(invoice.orderId);
    const buyer = db.farmById(invoice.farmId || order?.farmId);
    if (!buyer || !requisites(buyer)) throw new Error('Укажите покупателя в карточке счёта.');
    if (!seller.legalName || !seller.taxId || !seller.bankAccount) {
      throw new Error('В настройках организации заполните название, ИНН и расчётный счёт.');
    }
    const items = order?.items?.length ? order.items : order?.sku ? [order] : [];
    const rows = items.length ? items.map((item, index) => {
      const count = item.packs ?? item.qty;
      const lineTotal = item.sum ?? item.total;
      const rate = Number(item.price ?? (lineTotal != null && Number(count) > 0 ? lineTotal / count : NaN));
      const name = item.name || db.skuById(item.sku || item.skuId).name;
      return `<tr><td>${index + 1}</td><td>${e(name)}</td><td>${e(count)}</td>
        <td>${e(item.unit || 'шт.')}</td><td>${Number.isFinite(rate) ? e(money(rate)) : '—'}</td><td>${lineTotal != null || Number.isFinite(rate) ? e(money(lineTotal ?? Number(count) * rate)) : '—'}</td></tr>`;
    }).join('') : `<tr><td>1</td><td>Оплата по счёту</td><td>1</td><td>—</td><td>${e(money(invoice.amount))}</td><td>${e(money(invoice.amount))}</td></tr>`;
    const title = `Счёт на оплату № ${invoice.number || invoice.id}`;
    const body = `<h1>${e(title)}</h1>
      <p>${invoice.date ? `От ${e(day(invoice.date))}` : ''} ${invoice.due ? ` · Оплатить до ${e(day(invoice.due))}` : ''}</p>
      <div class="grid"><div><b>Поставщик</b>${requisites(seller, true)}</div>
      <div><b>Покупатель</b>${requisites(buyer)}</div></div>
      <table><thead><tr><th>№</th><th>Наименование</th><th>Кол-во</th><th>Ед.</th><th>Цена</th><th>Сумма</th></tr></thead>
      <tbody>${rows}</tbody></table><h2>К оплате ${e(money(invoice.amount))}</h2>
      ${seller.signatory ? `<p>${e(seller.signatoryTitle)} ${e(seller.signatory)}</p>` : ''}`;
    if (!popup.closed) printHtml(title, body, popup);
  } catch (cause) {
    popup.close();
    error.value = cause.message;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <button type="button" class="btn slim ghost" :disabled="busy" @click="print">{{ busy ? 'Подготовка…' : 'Печать счёта' }}</button>
  <span v-if="error" class="mini danger-text" role="alert">{{ error }}</span>
</template>
