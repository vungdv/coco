<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import OrderTable from './components/OrderTable.vue'
import LoginQrCard from './components/LoginQrCard.vue'
import SkeletonRows from './components/SkeletonRows.vue'
import LangSwitch from './components/LangSwitch.vue'
import TalkBar from './components/TalkBar.vue'
import TypedCommand from './components/TypedCommand.vue'
import CommandResults from './components/CommandResults.vue'
import RowResults from './components/RowResults.vue'
import EditSheet from './components/EditSheet.vue'
import NoteSheet from './components/NoteSheet.vue'
import WalkInDialog from './components/WalkInDialog.vue'
import { useNoteSheet } from './composables/useNoteSheet'
import { useWalkIn } from './composables/useWalkIn'
import { useRowCommands } from './composables/useRowCommands'
import type { Order } from './lib/orders'
import type { RowOp } from './lib/rowCommands'
import { useVoiceCommands } from './composables/useVoiceCommands'
import { speechCtor, type SpeechError } from './lib/speech'
import { demoVoiceRepo } from './lib/demoVoice'
import { supabaseVoiceRepo } from './lib/voiceRepo'
import type { Tracked } from './lib/voice'
import { intlTag, locale, t, type MessageKey } from './i18n'
import { useDateRoute } from './composables/useRoute'
import { useOrders } from './composables/useOrders'
import { initSession, sessionState, signOut } from './composables/useSession'

import { addDays, formatLong, formatParts, todayVN } from './lib/date'
import { useLoginQr } from './composables/useLoginQr'
import { checkHealth, hasBackend, supabaseLoginQrRepo, supabaseRepo } from './lib/supabase'
import { demoRepo } from './lib/demoRepo'

const LoginForm = defineAsyncComponent(() => import('./components/LoginForm.vue')) // lazy (M5)
const SetPasswordForm = defineAsyncComponent(() => import('./components/SetPasswordForm.vue'))
const repo = hasBackend ? supabaseRepo : demoRepo
const { date, setDate } = useDateRoute()
const toast = ref('')
let toastTimer: ReturnType<typeof setTimeout>
const showToast = (key: MessageKey) => { toast.value = t(key); clearTimeout(toastTimer); toastTimer = setTimeout(() => (toast.value = ''), 3500) }
const { orders, summary, loading, error, online, reload, toggle } = useOrders(repo, date, showToast)
const health = ref<boolean | null>(null)
const { qr: loginQr } = useLoginQr(hasBackend ? supabaseLoginQrRepo : null, online) // order-board 9.x

// Voice commands (spec v3 §7). Off in production until the Assistant handles them (§9 rollout).
const speech = speechCtor()
const voiceOn = !!speech && (!hasBackend || import.meta.env.VITE_VOICE === '1')
const { results, send, dismiss } = useVoiceCommands(hasBackend ? supabaseVoiceRepo : demoVoiceRepo, voiceOn)
const micDenied = ref(false)
const onSpeechError = (e: SpeechError) => { if (e === 'denied') micDenied.value = true; else showToast('voice.speechFailed') }
const highlight = ref<string | null>(null)
let highlightTimer: ReturnType<typeof setTimeout>
function flash(orderId: string | null) {
  highlight.value = orderId
  clearTimeout(highlightTimer)
  highlightTimer = setTimeout(() => (highlight.value = null), 2500)
}
function showOrder(r: Tracked) {
  if (r.date !== date.value) setDate(r.date)
  flash(r.result?.order_id ?? null)
}

// Row commands (spec v4): slide a row, Sửa / Huỷ / Xoá, applied to that order by id.
const { results: rowResults, busy, apply: applyRow, report, dismiss: dismissRow } = useRowCommands(repo)
const editing = ref<Order | null>(null)
async function runRow(o: Order, op: RowOp, quantity: number | null = null) {
  editing.value = null
  const r = await applyRow(o, op, quantity)
  if (r?.state === 'done' && op !== 'delete') flash(o.id)
}
const tag = computed(() => intlTag[locale.value])

// Walk-in form (spec v3.2): swipe right on the talk bar; saved without the Assistant.
const { state: walkIn, walk } = useWalkIn(repo, () => orders.value, r => { report(r); flash(r.orderId) })
watch(date, () => walk.close())

// Order notes (spec v3.3): swipe a row, record a note by voice. It doesn't use the Assistant, so VITE_VOICE
// doesn't gate it.
const { state: noting, off: noteOff, sheet: noteSheet } = useNoteSheet(repo, speech,
  r => { report(r); if (r.state === 'done') flash(r.orderId) })
watch(date, () => noteSheet.close())
const notingOrder = computed(() => orders.value.find(o => o.id === noting.value?.order.id) ?? noting.value?.order)
const parts = computed(() => formatParts(date.value, tag.value))
const isToday = computed(() => date.value === todayVN())
const signedIn = computed(() => hasBackend && sessionState.value === 'ok')
const isHealthRoute = location.hash.startsWith('#/health')

onMounted(async () => {
  initSession()
  if (hasBackend) health.value = await checkHealth()
})
</script>

<template>
  <main class="page" :class="{ voice: voiceOn }">
    <p v-if="isHealthRoute" class="health">{{ t(!hasBackend ? 'health.demo' : health ? 'health.ok' : 'health.bad') }}</p>

    <div v-if="sessionState === 'loading'" class="center">{{ t('app.loading') }}</div>
    <LoginForm v-else-if="sessionState === 'signedout'" />
    <SetPasswordForm v-else-if="sessionState === 'setpassword'" />
    <div v-else-if="sessionState === 'denied'" class="center">
      <p>{{ t('app.noAccess') }}</p>
      <button class="btn" @click="signOut">{{ t('app.signOut') }}</button>
    </div>

    <template v-else>
      <div v-if="!online" class="banner">{{ t('app.offline') }}</div>
      <header class="datebar">
        <button class="nav" :aria-label="t('app.prevDay')" @click="setDate(addDays(date, -1))">‹</button>
        <label class="when">
          <span class="eyebrow">{{ parts.weekday }}<span v-if="isToday" class="today"> · {{ t('app.today') }}</span></span>
          <span class="day">{{ parts.day }} <span class="caret" aria-hidden="true">▾</span></span>
          <input type="date" :value="date" :aria-label="t('app.pickDate', { date: formatLong(date, tag) })"
            @change="setDate(($event.target as HTMLInputElement).value)" />
        </label>
        <button class="nav" :aria-label="t('app.nextDay')" @click="setDate(addDays(date, 1))">›</button>
      </header>
      <button v-if="!isToday" class="link back-today" @click="setDate(todayVN())">{{ t('app.backToday') }}</button>

      <RowResults :results="rowResults" @dismiss="dismissRow" @show="flash" />
      <CommandResults v-if="voiceOn" :results="results" @dismiss="dismiss" @show="showOrder" />

      <LoginQrCard v-if="loginQr" :image="loginQr.image" />

      <dl class="stats">
        <div><dt>{{ t('stats.orders') }}</dt><dd>{{ summary.ordersLeft }}<small>/{{ summary.orders }}</small></dd></div>
        <div><dt>{{ t('stats.portions') }}</dt><dd>{{ summary.portionsLeft }}<small>/{{ summary.portions }}</small></dd></div>
      </dl>
      <p v-if="repo.mode === 'demo'" class="demo">{{ t('app.demoData') }}</p>

      <SkeletonRows v-if="loading" />
      <div v-else-if="error" class="state">
        <p>{{ t(error) }}</p><button class="btn" @click="reload">{{ t('app.retry') }}</button>
      </div>
      <div v-else-if="!orders.length" class="state empty">
        <span class="empty-icon" aria-hidden="true">🍲</span>
        <p>{{ t('app.empty') }}</p>
      </div>
      <OrderTable v-else :key="date" :orders="orders" :disabled="!online" :highlight="highlight" :busy="busy"
        :note-off="noteOff" @toggle="toggle" @edit="editing = $event" @note="noteSheet.open" @command="runRow" />
      <EditSheet v-if="editing" :order="editing" :disabled="!online || busy.has(editing.id)"
        @save="runRow(editing!, 'set', $event)" @close="editing = null" />

      <NoteSheet v-if="noting" :key="noting.order.id" :state="noting" :order="notingOrder!" :disabled="!online"
        :mic-off="noteOff" @start="noteSheet.start" @finish="noteSheet.finish" @cancel="noteSheet.cancel"
        @save="noteSheet.save" @close="noteSheet.close" />

      <WalkInDialog v-if="walkIn" :state="walkIn" :disabled="!online" @save-new="walk.saveNew" @save-edit="walk.saveEdit"
        @choose="walk.choose" @close="walk.close" />

      <template v-if="voiceOn">
        <TypedCommand v-if="micDenied" :date="date" :disabled="!online" @send="send" />
        <TalkBar v-else :speech="speech!" :date="date" :disabled="!online" @send="send" @name="walk.open"
          @hint="showToast('voice.hintHold')" @error="onSpeechError" />
      </template>
    </template>

    <footer class="foot">
      <span v-if="signedIn && health !== null" class="status" :class="{ bad: !health }">{{ t(health ? 'app.connected' : 'app.unreachable') }}</span>
      <LangSwitch />
      <button v-if="signedIn" class="link signout" @click="signOut">{{ t('app.signOut') }}</button>
    </footer>
    <div v-if="toast" class="toast" role="status">{{ toast }}</div>
  </main>
</template>
