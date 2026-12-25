<script setup>
import { packageLabel } from '@/data/stockCatalog';
import { ref } from 'vue';
import { useDbStore } from '@/stores/db';
import { organizationApi } from '@/api/organizationClient';
import { escapeHtml, printHtml } from '@/utils/spreadsheet';
import { useFormatters } from '@/composables/useFormatters';

const props = defineProps({ invoice: { type: Object, required: true } });
const db = useDbStore();
const { day } = useFormatters();
const busy = ref(false);
const error = ref('');
const e = (value) => escapeHtml(value ?? '');

const amount = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const som = (value) => amount.format(Number(value)) + ' сом';

function requisites(party) {
  return [party.legalName || party.shortName || party.name, party.taxId && `ИНН ${party.taxId}`,
    party.taxRegistrationCode && `КПП ${party.taxRegistrationCode}`, party.legalAddress || party.address,
    party.phone, party.email].filter(Boolean).map(e).join('<br>');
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
    if (!seller.legalName || !seller.taxId || !seller.bankAccount || !seller.bankName || !seller.bankCode) {
      throw new Error('В настройках организации заполните название, ИНН, банк, БИК и расчётный счёт.');
    }
    const items = order?.items?.length ? order.items : order?.sku ? [order] : [];
    const rows = items.length ? items.map((item, index) => {
      const count = item.packs ?? item.qty;
      const lineTotal = item.sum ?? item.total;
      const rate = Number(item.price ?? (lineTotal != null && Number(count) > 0 ? lineTotal / count : NaN));
      const name = item.name || db.skuById(item.sku || item.skuId)?.name || item.product || item.sku || item.skuId || 'Позиция заказа';
      return `<tr><td>${index + 1}</td><td>${e(name)}</td><td class="num">${e(count)}</td>
        <td>${e(packageLabel({ ...db.skuById(item.sku || item.skuId), ...item, name }, item.unit))}</td><td class="num">${Number.isFinite(rate) ? e(amount.format(rate)) : '—'}</td><td class="num">${lineTotal != null || Number.isFinite(rate) ? e(amount.format(lineTotal ?? Number(count) * rate)) : '—'}</td></tr>`;
    }).join('') : `<tr><td>1</td><td>Оплата по счёту</td><td>1</td><td>—</td><td>${e(som(invoice.amount))}</td><td>${e(som(invoice.amount))}</td></tr>`;
    const title = `Счёт на оплату № ${invoice.number || invoice.id}`;
    const bank = [
      ['Получатель платежа', seller.legalName], ['ИНН получателя', seller.taxId],
      ['Банк получателя', seller.bankName], ['БИК', seller.bankCode],
      ['Расчётный счёт', seller.bankAccount], ['Корреспондентский счёт', seller.correspondentAccount],
      ['SWIFT', seller.swift],
    ].filter(([, value]) => value).map(([label, value]) => `<tr><th>${e(label)}</th><td>${e(value)}</td></tr>`).join('');
    const orderNumber = order?.number || order?.num;
    const body = `<section class="document">
      <table class="payment-requisites" aria-label="Банковские реквизиты"><tbody>${bank}</tbody></table>
      <h1>${e(title)}${invoice.date ? ` от ${e(day(invoice.date))}` : ''}</h1>
      <div class="grid"><div><b>Поставщик</b>${requisites(seller)}</div>
      <div><b>Покупатель</b>${requisites(buyer)}</div></div>
      ${orderNumber ? `<p><b>Основание:</b> заказ № ${e(orderNumber)}</p>` : ''}
      ${invoice.due ? `<p><b>Оплатить до:</b> ${e(day(invoice.due))}</p>` : ''}
      <table><thead><tr><th>№</th><th>Наименование товара</th><th class="num">Количество</th><th>Ед.</th><th class="num">Цена, сом</th><th class="num">Сумма, сом</th></tr></thead>
      <tbody>${rows}</tbody><tfoot><tr><th colspan="5" class="num">Всего к оплате</th><td class="num">${e(som(invoice.amount))}</td></tr></tfoot></table>
      ${seller.taxRegime ? `<p class="small">Налоговый статус поставщика: ${e(seller.taxRegime)}</p>` : ''}
      <p><b>Назначение платежа:</b> оплата по счёту № ${e(invoice.number || invoice.id)}${invoice.date ? ` от ${e(day(invoice.date))}` : ''}.</p>
      <div class="sign"><div><b>${e(seller.signatoryTitle || 'Уполномоченное лицо')}</b><div class="line"></div>Подпись / ${e(seller.signatory || 'ФИО')}</div></div>
      </section>`;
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
