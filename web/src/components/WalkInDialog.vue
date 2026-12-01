<script setup lang="ts">
import { computed } from 'vue'
import EditSheet from './EditSheet.vue'
import WalkInForm from './WalkInForm.vue'
import WalkInQuestion from './WalkInQuestion.vue'
import { formatShortDay } from '../lib/date'
import type { Existing, WalkInState } from '../lib/walkIn'
import { intlTag, locale, t, type MessageKey } from '../i18n'

// spec v3.2 §4: shows the dialog for the current walk-in step.
const props = defineProps<{ state: WalkInState; disabled: boolean }>()
const emit = defineEmits<{
  saveNew: [name: string, quantity: number]; saveEdit: [quantity: number]; choose: [order: Existing]; close: []
}>()
const ERRORS: Record<NonNullable<WalkInState['error']>, MessageKey> = {
  network: 'row.sendFailed', conflict: 'row.conflict', not_open: 'row.notOpen',
}
const dateLabel = computed(() => formatShortDay(props.state.date, intlTag[locale.value]))
const error = computed(() => (props.state.error ? t(ERRORS[props.state.error]) : undefined))
const off = computed(() => props.disabled || props.state.saving)
// closing can't undo a request already sent, so it waits for the answer
const close = () => { if (!props.state.saving) emit('close') }
</script>
<template>
  <WalkInForm v-if="state.step.kind === 'new'" :initial-name="state.step.name" :date-label="dateLabel" :disabled="off"
    :error="error" @save="(name, quantity) => emit('saveNew', name, quantity)" @close="close" />
  <EditSheet v-else-if="state.step.kind === 'edit'" :key="state.step.order.id" :order="state.step.order" :disabled="off"
    :date-label="dateLabel" :close-label="t('walkin.cancel')" :error="error" @save="emit('saveEdit', $event)" @close="close" />
  <WalkInQuestion v-else :step="state.step" :date-label="dateLabel" @choose="emit('choose', $event)" @close="close" />
</template>
