<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import type { Order } from '../lib/orders'
import { canSave, clampQuantity, MAX_QUANTITY } from '../lib/rowCommands'
import { t } from '../i18n'

// spec v4 §7.2: set the new number of portions; Lưu sends `set N`.
const props = defineProps<{
  order: Pick<Order, 'customer_name' | 'quantity'>; disabled: boolean
  dateLabel?: string; closeLabel?: string; error?: string // the walk-in form (spec v3.2 F1, U4)
}>()
const emit = defineEmits<{ save: [quantity: number]; close: [] }>()
const n = ref(props.order.quantity)
const total = computed(() => props.order.quantity)
const ok = computed(() => !props.disabled && canSave(n.value, total.value))
const input = ref<HTMLInputElement>()
const sheet = ref<HTMLElement>()

const step = (d: number) => { n.value = clampQuantity(n.value + d) }
function onInput(e: Event) { n.value = clampQuantity(Number((e.target as HTMLInputElement).value)) }
function save() { if (ok.value) emit('save', clampQuantity(n.value)) }
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
onMounted(async () => { document.addEventListener('keydown', onKey); await nextTick(); sheet.value?.focus() })
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
</script>
<template>
  <div class="sheet-back" @click.self="emit('close')">
    <section ref="sheet" class="sheet" role="dialog" aria-modal="true" aria-labelledby="edit-title" tabindex="-1">
      <h2 id="edit-title" class="sheet-title">{{ order.customer_name }}
        <small>· {{ t('row.current', { quantity: total }) }}</small></h2>
      <p v-if="dateLabel" class="sheet-date">{{ dateLabel }}</p>
      <div class="stepper">
        <button type="button" class="step" :aria-label="t('row.less')" :disabled="n <= 0" @click="step(-1)">−</button>
        <input ref="input" class="qty-input" type="number" inputmode="numeric" min="0" :max="MAX_QUANTITY"
          :aria-label="t('row.quantity')" :value="n" @input="onInput" @focus="input?.select()" @keydown.enter="save" />
        <button type="button" class="step" :aria-label="t('row.more')" :disabled="n >= MAX_QUANTITY" @click="step(1)">+</button>
      </div>
      <p class="preview" aria-live="polite">
        <template v-if="n === total">&nbsp;</template>
        <template v-else-if="n === 0">{{ t('row.previewZero') }}</template>
        <template v-else>{{ t('row.preview', { quantity: n, before: total }) }}</template>
      </p>
      <p v-if="error" class="sheet-error" role="alert">{{ error }}</p>
      <div class="sheet-actions">
        <button type="button" class="btn ghost" @click="emit('close')">{{ closeLabel ?? t('row.close') }}</button>
        <button type="button" class="btn primary" :disabled="!ok" @click="save">{{ t('row.save') }}</button>
      </div>
    </section>
  </div>
</template>
