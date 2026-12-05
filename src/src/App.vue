<template>
  <FieldBackdrop />
  <MobileLayout v-if="isMobile" />
  <template v-else>
    <AppSidebar />
    <div class="main-col">
      <TopBar />
      <main class="main-content">
        <!-- The map stays alive across tabs so returning to it doesn't rebuild
             MapLibre and reload the city; see TreeMap's onActivated. -->
        <router-view v-slot="{ Component }">
          <KeepAlive include="MapView">
            <component :is="Component" />
          </KeepAlive>
        </router-view>
      </main>
    </div>
    <ChatPanel />
  </template>
  <!-- On a phone the map route opens on its own entry screen (Near Me /
       Explore City), so the welcome waits for another page there. The desktop
       map shows it on the first visit; its Controls button reopens it. -->
  <WelcomeModal v-if="!(isMobile && route.name === 'map')" />
</template>

<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import FieldBackdrop from './components/FieldBackdrop.vue'
import AppSidebar from './components/AppSidebar.vue'
import MobileLayout from './components/MobileLayout.vue'
import ChatPanelPlaceholder from './components/ChatPanelPlaceholder.vue'
// The chat brings the LLM client and markdown renderer with it; load it
// beside the map rather than before it. See docs/MOBILE_LOAD_BUDGET.md.
// Its column is held from first paint (ChatPanelPlaceholder), so the page does
// not shift left when it arrives.
const ChatPanel = defineAsyncComponent({
  loader: () => import('./components/ChatPanel.vue'),
  loadingComponent: ChatPanelPlaceholder,
  delay: 0,
})
import TopBar from './components/TopBar.vue'
import WelcomeModal from './components/WelcomeModal.vue'
import { useIsMobile } from './composables/useIsMobile'
import { CITY_CONFIG, useMapData, type CityCode } from './composables/useMapData'
import { useMapLifecycle } from './composables/useMapLifecycle'

const { isMobile } = useIsMobile()
const { selectedCity } = useMapData()
const { activateCity } = useMapLifecycle()
const route = useRoute()
const router = useRouter()

void router.isReady().then(() => {
  const value = route.query.city
  const city = Array.isArray(value) ? value[0] : value
  if (typeof city === 'string' && city in CITY_CONFIG && city !== selectedCity.value) {
    activateCity(city as CityCode)
  }
})
</script>
