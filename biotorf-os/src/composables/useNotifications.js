import { computed, onMounted, onBeforeUnmount, ref } from 'vue';
import { employeeMessagesApi } from '@/api/crmClient';
import { authState } from '@/api/authClient';
import { useDbStore, isLate } from '@/stores/db';
import { useUiStore } from '@/stores/ui';
import { useFormatters } from '@/composables/useFormatters';

export function useNotifications() {
  const db = useDbStore();
  const ui = useUiStore();
  const { day, money } = useFormatters();

  const unread = ref([]);
  let timer;
  let loading = false;
  async function refreshUnread() {
    if (!authState.token || loading || document.hidden) return;
    loading = true;
    try {
      unread.value = await employeeMessagesApi.unread();
    } catch { /* Keep the last known count while the API is unavailable. */ }
    finally { loading = false; }
  }
  onMounted(() => {
    refreshUnread();
    timer = setInterval(refreshUnread, 12000);
    window.addEventListener('focus', refreshUnread);
    window.addEventListener('biotorf-employee-messages', refreshUnread);
  });
  onBeforeUnmount(() => {
    clearInterval(timer);
    window.removeEventListener('focus', refreshUnread);
    window.removeEventListener('biotorf-employee-messages', refreshUnread);
  });

  const items = computed(() => {
    const out = unread.value.map(({ login, name, count }) => ({
      sev: 'amber', title: 'Сообщения от ' + name, meta: 'Непрочитанных: ' + count, count,
      open: () => ui.openEmployeeMessages(login),
    }));
    for (const t of db.tasks) {
      if (!['Выполнена', 'Отменена', 'Отменена автоматически'].includes(t.status) && isLate(t.due))
        out.push({ sev: 'red', title: `Просрочена задача: ${t.title}`, meta: `Исполнитель ${t.owner} · срок ${day(t.due)}`, open: () => ui.openRecord('task', t.id) });
    }
    for (const f of db.farms) {
      if (isLate(f.next))
        out.push({ sev: 'amber', title: `Контакт без действия: ${f.name}`, meta: `Хозяйство · следующий контакт был ${day(f.next)}`, open: () => ui.openClient(f.id) });
    }
    for (const l of db.leads) {
      if (['Новый лид', 'В работе'].includes(l.status) && isLate(l.next))
        out.push({ sev: 'amber', title: `Лид без действия: ${l.name}`, meta: `${l.owner} · срок был ${day(l.next)}`, open: () => ui.openLeadCard(l.id) });
    }
    for (const p of db.pilots) {
      if (!['Завершен', 'Пилот прекращен'].includes(p.status) && isLate(p.nextCheck || p.next))
        out.push({ sev: 'amber', title: `Контроль пилота: ${p.title || p.id}`, meta: `Агрономия · проверка по плану ${day(p.nextCheck || p.next)}`, open: () => ui.openRecord('pilot', p.id) });
    }
    for (const inv of db.invoices) {
      if (['Отменён', 'Отменен'].includes(inv.status)) continue;
      const balance = db.invoiceBalance(inv);
      if (balance <= 0) continue;
      const overdue = isLate(inv.due);
      out.push({
        sev: overdue ? 'red' : 'amber',
        title: `${overdue ? 'Просрочен счёт' : 'Ожидает оплаты счёт'} ${inv.number}`,
        meta: `К оплате ${money(balance)} · ${inv.due ? 'срок ' + day(inv.due) : 'без срока оплаты'}`,
        open: () => ui.openRecord('invoice', inv.id),
      });
    }
    return out;
  });

  return items;
}
