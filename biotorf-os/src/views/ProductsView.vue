<script setup>
import { packageLabel, packLabel } from '@/data/stockCatalog';
import { FINISHED, isFinished, isPackaging, PASTE, RAW, rawCatalog, stockTypes, stockUnit } from '@/data/stockCatalog';
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useDbStore } from '@/stores/db';
import { usePermissions } from '@/composables/usePermissions';
import { useFormatters } from '@/composables/useFormatters';
import { useCrmPhotoCovers } from '@/composables/useCrmPhotoCovers';
import CrmRowModal from '@/components/CrmRowModal.vue';
import CrmPhotoGallery from '@/components/photos/CrmPhotoGallery.vue';
import CrmPhotoThumbnail from '@/components/photos/CrmPhotoThumbnail.vue';

const db = useDbStore();
const { canEditCollection } = usePermissions();
const { money } = useFormatters();
const filter = ref('');
const recipeTab = 'recipes';
function categoryFromRoute() {
  const value = new URLSearchParams(location.hash.split('?')[1]).get('catalog');
  return value === 'raw' ? RAW : value === recipeTab ? recipeTab : FINISHED;
}
const category = ref(categoryFromRoute());
const rawCategory = ref('');
const allRaw = computed(() => rawCatalog(db.skus));
const editor = ref(null);
const page = ref(1);
const pageSize = 24;
const visible = computed(() => {
  const query = filter.value.trim().toLowerCase();
  const rows = category.value === RAW ? allRaw.value : db.skus.filter(isFinished);
  return rows.filter((row) =>
    (category.value !== RAW || !rawCategory.value || isPackaging(row) === (rawCategory.value === 'packaging')) &&
    (!query || [row.name, row.cardNumber, row.line].join(' ').toLowerCase().includes(query)));
});
const pageCount = computed(() => Math.max(1, Math.ceil(visible.value.length / pageSize)));
const shownProducts = computed(() => visible.value.slice((page.value - 1) * pageSize, page.value * pageSize));
watch([filter, category, rawCategory], () => { page.value = 1; });
watch(pageCount, (count) => { page.value = Math.min(page.value, count); });
const { covers, setCover } = useCrmPhotoCovers('skus', () => shownProducts.value.map((product) => product.id));

const readPhotoSelection = () => new URLSearchParams(location.hash.split('?')[1]).get('sku');
const selectedSku = ref(readPhotoSelection());
const product = computed(() => db.skus.find((row) => String(row.id) === selectedSku.value));
const galleryHeading = ref(null);
function productPhotos(id) { return '#/products?' + new URLSearchParams({ sku: id }); }
function syncPhotoSelection() {
  selectedSku.value = readPhotoSelection();
  if (!selectedSku.value && new URLSearchParams(location.hash.split('?')[1]).has('catalog')) {
    category.value = categoryFromRoute();
  }
}
onMounted(() => window.addEventListener('hashchange', syncPhotoSelection));
onBeforeUnmount(() => window.removeEventListener('hashchange', syncPhotoSelection));
watch(galleryHeading, (heading) => {
  heading?.focus({ preventScroll: true });
  heading?.scrollIntoView({ block: 'nearest' });
});

function openNewProduct() {
  editor.value = { record: null, initial: {
    type: category.value,
    unit: category.value === RAW ? '' : 'pcs',
    category: category.value === RAW && rawCategory.value === 'packaging' ? 'packaging' : '',
  } };
}

function openPhotosForNewProduct(record) {
  if (!editor.value?.record && record?.id) location.hash = productPhotos(record.id);
}
</script>

<template>
  <section>
    <div class="pagehead">
      <div>
        <h1 data-tour="products-view">Каталог товаров</h1>
        <p class="subtitle">Сырьё и упаковка для производства, готовая продукция для продаж.</p>
      </div>
      <button v-if="category !== recipeTab && canEditCollection('skus')" class="btn primary" data-tour="product-create" @click="openNewProduct">Добавить товар</button>
    </div>
    <CrmRowModal
      v-if="editor"
      inline
      :key="editor.record?.id || 'new'"
      coll="skus" :recipe-only="Boolean(editor.recipe)"
      :record="editor.record" :initial-values="editor.initial || {}"
      @saved="openPhotosForNewProduct"
      @close="editor = null"
    />

    <section v-if="product && !editor" :key="product.id" class="panel product-photos" :aria-label="`Фото товара ${product.name || product.id}`">
      <header class="product-head">
        <h2 ref="galleryHeading" tabindex="-1">{{ product.name || product.id }}</h2>
        <a class="btn slim ghost" href="#/products">Закрыть фото</a>
      </header>
      <CrmPhotoGallery collection="skus" :record-id="String(product.id)" :record-name="product.name"
        :editable="canEditCollection('skus')" @loaded="setCover(product.id, $event)" @changed="setCover(product.id, $event)" />
    </section>

    <div class="toolbar">
      <div class="actionbar" role="group" aria-label="Раздел каталога">
      <button v-for="(label, key) in stockTypes" :key="key" type="button" class="btn slim"
        :class="{ primary: category === key }" :data-tour="'catalog-' + key" :aria-pressed="category === key" @click="category = key">{{ label }}</button>
      <button type="button" class="btn slim" :class="{ primary: category === recipeTab }" data-tour="catalog-recipes" :aria-pressed="category === recipeTab" @click="category = recipeTab">Рецептуры</button>
      </div>
      <label v-if="category === RAW">
        <span class="sr-only">Категория сырья</span>
        <select v-model="rawCategory" class="select" aria-label="Категория сырья">
          <option value="">Всё сырьё</option>
          <option value="material">Материалы</option>
          <option value="packaging">Тара и упаковка</option>
        </select>
      </label>
      <input v-model="filter" type="search" class="input" aria-label="Поиск товара" placeholder="Название или номер карточки" />
      <a href="#/registry?table=skus">Полный реестр товаров</a>
    </div>
    <div v-if="visible.length" class="product-grid">
      <article v-for="row in shownProducts" :key="row.id" class="panel product">
        <header class="product-summary">
          <a v-if="row.id !== PASTE.id" class="product-cover" :href="productPhotos(row.id)" :aria-label="`Открыть фото товара ${row.name || row.id}`">
            <CrmPhotoThumbnail collection="skus" :record-id="String(row.id)" :cover-id="covers.get(String(row.id))?.id ?? ''">
              <template #fallback><span class="product-photo-empty">Нет фото</span></template>
            </CrmPhotoThumbnail>
          </a>
          <span v-else class="product-cover">{{ stockUnit(row) }}</span>
          <div>
            <div class="product-head">
              <h2>{{ row.name || row.id }}</h2>
              <span v-if="isPackaging(row)" class="pill">Тара и упаковка</span>
              <span v-else-if="row.line" class="pill">{{ row.line }}</span>
            </div>
            <p class="subtitle">{{ [row.cardNumber ? '№ ' + row.cardNumber : '', isFinished(row) && row.pack ? packLabel(row.pack) + ' · ' + packageLabel(row) : stockUnit(row), row.price != null && row.price !== '' ? money(row.price) : ''].filter(Boolean).join(' · ') }}</p>
          </div>
        </header>
        <ul v-if="row.components?.length" class="mini">
          <li v-for="component in row.components" :key="component.sku">{{ db.skuById(component.sku)?.name || (component.sku === PASTE.id ? PASTE.name : 'Компонент') }} · {{ component.qty }} {{ stockUnit(component.sku === PASTE.id ? PASTE : db.skuById(component.sku)) }}</li>
        </ul>
        <p v-else-if="isFinished(row)" class="subtitle">Рецептура ещё не задана.</p>
        <div class="actionbar">
          <a v-if="row.id !== PASTE.id" class="btn slim" :href="productPhotos(row.id)" data-tour="product-photos">Фото</a>
          <button v-if="category !== recipeTab && row.id !== PASTE.id && canEditCollection('skus')" class="btn slim ghost" @click="editor = { record: row }">Изменить</button>
          <button v-if="isFinished(row) && canEditCollection('skus')" class="btn slim ghost" @click="editor = { record: row, recipe: true }">{{ row.components?.length ? 'Изменить рецептуру' : 'Задать рецептуру' }}</button>
        </div>
      </article>
    </div>
    <p v-else class="empty">Товары не найдены.</p>
    <nav v-if="pageCount > 1" class="actionbar product-pages" aria-label="Страницы каталога">
      <button type="button" class="btn slim" :disabled="page === 1" @click="page -= 1">Назад</button>
      <span>Страница {{ page }} из {{ pageCount }}</span>
      <button type="button" class="btn slim" :disabled="page === pageCount" @click="page += 1">Дальше</button>
    </nav>
  </section>
</template>

<style scoped>
.product-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 260px), 1fr)); gap: 12px; }
.product h2, .product-photos h2 { margin: 0; font-size: 17px; overflow-wrap: anywhere; }
.product-head { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: start; margin-bottom: 4px; }
.product-summary { display: grid; grid-template-columns: 56px minmax(0, 1fr); align-items: center; gap: 10px; }
.product-summary .subtitle { overflow-wrap: anywhere; }
.product-cover { display: grid; place-items: center; aspect-ratio: 1; border-radius: 10px; overflow: hidden; background: var(--surface-soft, #eef5ef); color: var(--muted); text-decoration: none; }
.product-photo-empty { font-size: 10px; }
.product-photos { margin: 0 0 14px; }
.product-photos .product-head { margin-bottom: 12px; }
.product-pages { margin-block-start: 14px; }
</style>
