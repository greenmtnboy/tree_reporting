<template>
  <div ref="mapContainer" class="tree-map" :class="{ 'tree-map--mobile': props.simplified, 'tree-map--placing': placingDeepLinkCamera }"></div>
  <MapCompass
    v-if="!displayError"
    :bearing="mapBearing"
    :disabled="cameraLocked"
    :collapsible="!!props.simplified"
    @select="swoopToBearing"
  />
  <div v-if="isInitialLoading" class="map-loading" :class="{ 'map-loading--steps': nearbyLocation }" role="status" aria-live="polite">
    <MapLoadProgress v-if="nearbyLocation" :steps="NEARBY_LOAD_STEPS" :current="nearbyLoadStep" />
    <template v-else>{{ loadingMessage }}</template>
  </div>
  <div v-else-if="tileRefreshing" class="map-loading map-refreshing">{{ tileRefreshMessage }}</div>
  <div v-if="displayError" class="map-error">{{ displayError }}</div>
  <MapFetchIndicator :active="fetchingTrees" :mobile="!!props.simplified" />
  <div v-if="spriteDebug" class="sprite-debug">
    <div aria-hidden="true">{{ spriteDebug }}</div>
    <label class="sprite-debug-control">
      Max sprites
      <select :value="spriteLimitChoice" aria-label="Maximum tree sprites" @change="chooseSpriteLimit">
        <option value="auto">Auto (adjusts itself)</option>
        <option v-for="n in SPRITE_LIMIT_CHOICES" :key="n" :value="n">{{ n.toLocaleString() }}</option>
      </select>
    </label>
    <label class="sprite-debug-control">
      Sprite distance
      <select :value="spriteDistanceChoice" aria-label="Sprite distance" @change="chooseSpriteDistance">
        <option value="off">Off (as far as the budget reaches)</option>
        <option v-for="m in SPRITE_DISTANCE_CHOICES" :key="m" :value="m">{{ (m / 1000).toLocaleString() }} km</option>
      </select>
    </label>
    <label class="sprite-debug-control">
      Map date
      <input type="date" :value="mapDateParam ?? ''" aria-label="Map date" data-testid="map-date" @change="chooseMapDate(($event.target as HTMLInputElement).value || null)">
      <button v-if="mapDateParam" type="button" @click="chooseMapDate(null)">Today</button>
    </label>
    <canvas ref="radarCanvas" class="sprite-radar" aria-hidden="true" />
  </div>
  <div v-if="mapWindow?.reason && !windowNoticeDismissed && !isInitialLoading" class="map-window-notice" role="status">
    <span>{{ mapWindow.reason === 'reloaded'
      ? 'The map reloaded last time, so it is holding a smaller area to stay within this phone’s memory.'
      : 'Holding a smaller area of the map to stay within this phone’s memory.' }}</span>
    <button type="button" @click="chooseFullDetail()">Try full detail</button>
    <button type="button" aria-label="Dismiss" @click="windowNoticeDismissed = true">&times;</button>
  </div>
  <div v-if="floorHintVisible" class="map-floor-hint" role="status">Zoomed out as far as this phone can hold here</div>
  <div v-if="nearbyEmpty && !isInitialLoading && !displayError" class="nearby-empty" role="status">
    {{ hasUrlFilters ? 'No matching trees in this view. Try zooming out or clearing the filters.' : 'No mapped trees in this view. Try zooming out or exploring a city.' }}
  </div>
  <div v-if="!isInitialLoading || hasUrlFilters" class="map-legend" :class="{ 'map-legend--mobile': props.simplified }" role="region" aria-label="Map legend">
    <div v-if="hasUrlFilters" class="legend-scope" aria-live="polite">
      <strong>Filtered trees</strong>
      <div v-for="field in activeUrlFilters" :key="field.name"><span>{{ field.name }}: </span><i>{{ field.values.join(' or ') }}</i></div>
      <span v-if="isInitialLoading || tileRefreshing">Loading matching trees…</span>
      <span v-else>Only matching trees are shown.</span>
      <button type="button" class="legend-clear" @click="clearUrlFilters">Show all trees</button>
    </div>
    <div v-if="chatScope" class="legend-scope" data-testid="chat-scope" aria-live="polite">
      <strong>Chat filter</strong>
      <span>{{ chatScope === 'rule' ? 'Only matching trees are shown, wherever the map goes.' : 'Only the trees the chat picked are shown.' }}</span>
      <button type="button" class="legend-clear" @click="clearMapTreeIdFilter">Show all trees</button>
    </div>
    <label class="legend-color-control">
      Color by
      <select aria-label="Color trees by" :value="customColors ? 'custom' : mapColorBy" @change="changeMapColor">
        <option v-if="customColors" value="custom" disabled>Custom colors</option>
        <option value="dbh">Trunk diameter (DBH)</option>
        <option value="tree_form">Tree form</option>
        <option value="foliage">Leaf shade (seasonal)</option>
      </select>
    </label>
    <strong v-if="mapColorBy === 'dbh' && !customColors" class="legend-heading">Trunk diameter · inches (approx. cm)</strong>
    <strong v-if="mapColorBy === 'foliage' && !customColors" class="legend-heading" data-testid="foliage-legend-heading">{{ FOLIAGE_PHASE_LABEL[foliagePhaseNow] }}</strong>
    <div v-for="entry in legendEntries" :key="entry.color" class="legend-entry">
      <span class="legend-swatch" :style="{ background: entry.color }"></span>
      <span class="legend-label">{{ entry.label }}</span>
    </div>
    <template v-if="props.simplified && zoomLevel > CROWN_ZOOM_START">
      <div class="legend-entry crown-legend-start">
        <span class="legend-crown"></span><span class="legend-label">Recorded crown</span>
      </div>
      <div class="legend-entry">
        <span class="legend-crown legend-crown--predicted"></span><span class="legend-label">Predicted crown</span>
      </div>
    </template>
    <div v-else-if="zoomLevel > CROWN_ZOOM_START" class="legend-entry crown-legend-start">
      <span class="legend-label">Sized by recorded / predicted crown</span>
    </div>
  </div>
  <div v-if="!props.simplified" class="cache-refresh-wrap">
    <button type="button" class="map-controls-btn" data-testid="map-controls-button" aria-haspopup="dialog" @click="openWelcome()">
      <svg viewBox="0 0 16 12" aria-hidden="true">
        <rect x="0.75" y="0.75" width="14.5" height="10.5" rx="1.75" />
        <path d="M3.5 4h1M6 4h1M8.5 4h1M11 4h1.5M3.5 6.5h1M11 6.5h1.5M5 8.75h6" />
      </svg>
      Controls
    </button>
    <div v-if="!isInitialLoading" class="cache-refresh-btn-wrap">
      <button class="cache-refresh-btn" :disabled="cacheRefreshing" @click="void purgeAndRefresh()">&#x21BA;</button>
      <span class="cache-refresh-tooltip">Refresh map cache</span>
    </div>
    <div class="cache-refresh-btn-wrap">
      <button class="cache-refresh-btn" :class="{ 'cache-refresh-btn--on': mapDebugOn }" :aria-pressed="mapDebugOn" @click="mapDebugOn = !mapDebugOn">&#x2699;</button>
      <span class="cache-refresh-tooltip">{{ mapDebugOn ? 'Hide' : 'Show' }} map debug info</span>
    </div>
    <div v-if="dbPopulatedMs != null && !isInitialLoading" class="db-status-wrap">
      <span class="db-status-dot">&#x25CF;</span>
      <span class="db-status-tooltip">City DB populated; {{ dbPopulatedMs }}ms · {{ dbTreeCount?.toLocaleString() }} trees</span>
    </div>
  </div>
  <div v-if="props.simplified" class="city-selector city-selector--mobile">
    <CitySelector />
    <button
      class="city-btn locate-btn"
      :class="{ active: userLocation !== null }"
      :title="userLocation ? 'Pan to my location' : 'Show my location on the map'"
      @click="toggleUserLocation"
    >
      <svg class="locate-icon" viewBox="-8 -8 16 16" aria-hidden="true">
        <circle r="4.6" />
        <circle class="locate-icon-dot" r="1.5" />
        <path d="M0 -7.5V-4.6M0 4.6V7.5M-7.5 0H-4.6M4.6 0H7.5" />
      </svg>
      Find Me
    </button>
  </div>
  <button
    v-else
    class="locate-btn-desktop"
    :class="{ active: userLocation !== null }"
    :title="userLocation ? 'Pan to my location' : 'Show my location on the map'"
    @click="toggleUserLocation"
  >
    <svg class="locate-icon" viewBox="-8 -8 16 16" aria-hidden="true">
      <circle r="4.6" />
      <circle class="locate-icon-dot" r="1.5" />
      <path d="M0 -7.5V-4.6M0 4.6V7.5M-7.5 0H-4.6M4.6 0H7.5" />
    </svg>
    Find Me
  </button>

  <!-- Three-pane tree info card; a full-screen sheet on mobile -->
  <Teleport v-if="mapShown" to="body" :disabled="!props.simplified && !streetViewDocked">
  <div
    v-if="treeCardLoading && !selectedTree"
    ref="treeCardEl"
    class="tree-card tree-card--loading"
    :class="{ 'tree-card--sheet': props.simplified, 'tree-card--docked': streetViewDocked }"
    :style="treeCardStyle"
    role="status"
    aria-live="polite"
    @click.stop
  >
    <div class="tree-card-header">
      <div class="tree-card-header-main">
        <div class="tree-card-loading">
          <span class="tree-card-spinner" aria-hidden="true"></span>
          <span>Loading tree details…</span>
        </div>
        <button class="tree-card-close" @click="closeTreeCard" aria-label="Close">&#x2715;</button>
      </div>
    </div>
  </div>
  <div v-else-if="selectedTree" ref="treeCardEl" class="tree-card" :class="{ 'tree-card--sheet': props.simplified, 'tree-card--docked': streetViewDocked }" :style="treeCardStyle" @click.stop>
    <div class="tree-card-header">
      <div class="tree-card-header-main">
        <div class="tree-card-title-wrap">
          <div v-if="selectedTree.notable_name" class="tree-card-title" data-testid="tree-card-name">{{ selectedTree.notable_name }}</div>
          <div :class="selectedTree.notable_name ? 'tree-card-subtitle' : 'tree-card-title'">{{ selectedTree.display_name || 'Unknown tree' }}<span v-if="scientificName && scientificName !== selectedTree.display_name" class="tree-card-binomial"> (<span class="tree-card-species">{{ scientificName }}</span><span v-if="selectedTree.cultivar"> '{{ selectedTree.cultivar }}'</span>)</span></div>
        </div>
        <div class="tree-card-header-actions">
          <button v-if="!simplified && firebaseAvailable" type="button" class="tree-card-correction"
            data-testid="tree-report-link" @click="openCheckin('update')">Correct or confirm info</button>
          <button
            v-if="canCheckInToSelectedTree"
            class="tree-card-checkin"
            @click="openCheckin('checkin')"
          >Check in</button>
          <button class="tree-card-close" @click="closeTreeCard" aria-label="Close">&#x2715;</button>
        </div>
      </div>
    </div>

    <div class="tree-card-body">
      <!-- Left pane: this tree -->
      <div class="tree-card-pane tree-card-pane--tree">
        <div class="tree-card-section-label">This tree</div>
        <div v-if="selectedTree.notable" class="tc-notable" data-testid="tree-notable">
          <span class="tc-notable-badge">Notable tree</span>
          <p v-if="selectedTree.significance" class="tc-description" data-testid="tree-significance">{{ selectedTree.significance }}</p>
          <a v-if="notableSourceUrl" class="tc-notable-source" :href="notableSourceUrl" target="_blank" rel="noopener noreferrer">Source</a>
        </div>
        <p v-if="showPredictionNote" class="tc-prediction-note" data-testid="tree-prediction-note">This tree is predicted from aerial imagery; check in to confirm its existence.</p>
        <p v-if="treeReviewNote" class="tc-prediction-note tc-review-note" data-testid="tree-review-note">{{ treeReviewNote }}</p>
        <div class="tc-grid">
          <template v-if="selectedTree.tree_id">
            <span class="tc-label">ID</span><span class="tc-value">{{ selectedTree.tree_id }}</span>
          </template>
          <template v-if="formatDataSource(selectedTree.data_source)">
            <span class="tc-label">Source</span><span class="tc-value">{{ formatDataSource(selectedTree.data_source) }}</span>
          </template>
          <template v-if="formatPlantDate(selectedTree.plant_date)">
            <span class="tc-label">Planted</span><span class="tc-value">{{ formatPlantDate(selectedTree.plant_date) }}</span>
          </template>
          <template v-if="formatTreeAge(selectedTree.plant_date)">
            <span class="tc-label">Age</span><span class="tc-value">{{ formatTreeAge(selectedTree.plant_date) }}</span>
          </template>
          <template v-if="formatDbh(selectedTree.dbh)">
            <span class="tc-label">Trunk diameter</span><span class="tc-value">{{ formatDbh(selectedTree.dbh) }}</span>
          </template>
          <template v-if="formatCrownWidth(selectedTree.crown_width_m)">
            <span class="tc-label">Crown spread</span><span class="tc-value">{{ formatCrownWidth(selectedTree.crown_width_m) }}</span>
          </template>
          <template v-if="selectedTreeHeight">
            <span class="tc-label">Height</span>
            <span class="tc-value" data-testid="tree-height">{{ selectedTreeHeight.value }} <span class="tc-hint">{{ selectedTreeHeight.hint }}</span></span>
          </template>
          <template v-if="selectedTree.ecological_fit">
            <span class="tc-label">Ecological fit</span><span class="tc-value">{{ selectedTree.ecological_fit }}</span>
          </template>
        </div>
        <TreeScaleFigure v-if="selectedTreeScale" :scale="selectedTreeScale" />
        <div v-if="checkinStats && (simplified || checkinStats.count > 0)" class="tc-social" data-testid="tree-checkin-count">
          <span class="tc-social-count">{{ checkinCountLabel }}</span>
        </div>
        <button
          v-if="simplified && canCheckInToSelectedTree"
          type="button"
          class="tc-report-link"
          data-testid="tree-report-link"
          @click="openCheckin('update')"
        >Missing or mapped wrong? Report it</button>
        <button v-if="selectedTreeAnchor" type="button" class="tc-report-link" @click="streetViewOpen = true">Street View</button>
      </div>

      <!-- Center pane: species info -->
      <div class="tree-card-pane tree-card-pane--species">
        <div class="tree-card-section-label">Species</div>

        <p v-if="speciesDescription" class="tc-description">{{ speciesDescription }}</p>

        <div class="tc-grid">
          <template v-if="formatTitleCase(selectedTree.tree_form)">
            <span class="tc-label">Form</span><span class="tc-value">{{ formatTitleCase(selectedTree.tree_form) }}</span>
          </template>
          <template v-if="selectedTree.is_evergreen != null">
            <span class="tc-label">Evergreen</span><span class="tc-value">{{ selectedTree.is_evergreen ? 'Yes' : 'No' }}</span>
          </template>
          <template v-if="selectedTree.mature_height_max_ft != null">
            <span class="tc-label">Mature height</span><span class="tc-value">{{ formatRange(selectedTree.mature_height_min_ft, selectedTree.mature_height_max_ft, 'ft') }}</span>
          </template>
          <template v-if="selectedTree.canopy_spread_max_ft != null">
            <span class="tc-label">Canopy spread</span><span class="tc-value">{{ formatRange(selectedTree.canopy_spread_min_ft, selectedTree.canopy_spread_max_ft, 'ft') }}</span>
          </template>
          <template v-if="selectedTree.growth_rate != null">
            <span class="tc-label">Growth rate</span><span class="tc-value">{{ formatTitleCase(selectedTree.growth_rate) }}</span>
          </template>
          <template v-if="selectedTree.lifespan_max_years != null">
            <span class="tc-label">Lifespan</span><span class="tc-value">{{ formatRange(selectedTree.lifespan_min_years, selectedTree.lifespan_max_years, 'years') }}</span>
          </template>
          <template v-if="selectedTree.water_needs != null">
            <span class="tc-label">Water needs</span><span class="tc-value">{{ formatTitleCase(selectedTree.water_needs) }}</span>
          </template>
          <template v-if="selectedTree.drought_tolerance != null">
            <span class="tc-label">Drought tol.</span><span class="tc-value">{{ formatTitleCase(selectedTree.drought_tolerance) }}</span>
          </template>
          <template v-if="selectedTree.sun_exposure?.length">
            <span class="tc-label">Sun exposure</span><span class="tc-value">{{ formatSunExposure(selectedTree.sun_exposure) }}</span>
          </template>
          <template v-if="selectedTree.bloom_months?.length">
            <span class="tc-label">Bloom period</span><span class="tc-value">{{ formatBloomMonths(selectedBloomMonths) }}</span>
          </template>
          <template v-if="selectedTree.wildlife_value != null">
            <span class="tc-label">Wildlife value</span><span class="tc-value">{{ formatTitleCase(selectedTree.wildlife_value) }}</span>
          </template>
          <template v-if="selectedTree.fire_risk != null">
            <span class="tc-label">Fire risk</span><span class="tc-value">{{ formatTitleCase(selectedTree.fire_risk) }}</span>
          </template>
          <template v-if="speciesShades.length">
            <span class="tc-label">Shades</span>
            <span class="tc-value tc-shades" data-testid="tree-shades">
              <span v-for="shade in speciesShades" :key="shade.label + shade.color" class="tc-swatch" :style="{ background: shade.color }" :title="shade.label" :aria-label="shade.label"></span>
            </span>
          </template>
        </div>
      </div>

      <!-- Right pane: photo. A community submission has a photo of this exact
           tree, and any tree can collect reviewed visitor photos from
           check-ins; everything else can only show a stock photo of the
           species. -->
      <div class="tree-card-pane tree-card-pane--photos">
        <div class="tree-card-section-label">
          {{ selectedTree.submission_photo_url || visitorPhotoUrl ? 'Photo of this tree' : selectedTree.photo_url ? 'Leaf' : unknownSpecies ? 'Unidentified tree' : 'Species photo' }}
        </div>
        <div v-if="selectedTree.submission_photo_url" class="tc-photo-wrap">
          <img
            :src="selectedTree.submission_photo_url"
            :alt="`Submitted photo of ${selectedTree.species || 'this tree'}`"
            class="tc-photo"
            loading="lazy"
          />
          <div class="tc-photo-footer">
            <span class="tc-photo-attr">Submitted by a community contributor</span>
          </div>
        </div>
        <div v-else-if="visitorPhotoUrl" class="tc-photo-wrap" data-testid="tree-visitor-photo">
          <img
            :src="visitorPhotoUrl"
            :alt="`Visitor photo of ${selectedTree.species || 'this tree'}`"
            class="tc-photo"
            loading="lazy"
          />
          <div class="tc-photo-footer">
            <span class="tc-photo-attr">{{ visitorPhotoCaption }}</span>
          </div>
          <div v-if="(treePhotos?.photoUrls.length ?? 0) > 1" class="tc-photo-thumbs">
            <button
              v-for="(url, i) in treePhotos!.photoUrls"
              :key="url"
              type="button"
              class="tc-photo-thumb"
              :class="{ 'tc-photo-thumb--active': i === visitorPhotoIndex }"
              :aria-label="`Visitor photo ${i + 1}`"
              @click="visitorPhotoIndex = i"
            ><img :src="url" alt="" loading="lazy" /></button>
          </div>
        </div>
        <div v-else-if="selectedTree.photo_url" class="tc-photo-wrap">
          <img
            :src="selectedTree.photo_url"
            :alt="`Leaf of ${selectedTree.species || 'this species'}`"
            class="tc-photo"
            loading="lazy"
          />
          <div v-if="selectedTree.photo_attribution" class="tc-photo-footer">
            <span class="tc-photo-attr">{{ selectedTree.photo_attribution }}</span>
          </div>
        </div>
        <div v-else-if="unknownSpecies" class="tc-unknown-tree">
          <div class="tc-photo tc-unknown-tree-symbol" aria-hidden="true">?</div>
          <span>Species not recorded</span>
        </div>
        <div v-else class="tc-photo-placeholder">No photo available</div>
        <!-- The reviewer selects a whole-tree view for the legacy trunk photo field. -->
        <div v-if="selectedTree.trunk_photo_url" class="tc-photo-wrap tc-photo-wrap--trunk">
          <div class="tree-card-section-label">Full tree</div>
          <img
            :src="selectedTree.trunk_photo_url"
            :alt="`Full tree — ${selectedTree.species || 'unidentified species'}`"
            class="tc-photo"
            loading="lazy"
          />
          <div v-if="selectedTree.trunk_photo_attribution" class="tc-photo-footer">
            <span class="tc-photo-attr">{{ selectedTree.trunk_photo_attribution }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
  </Teleport>

  <StreetViewDialog v-if="streetViewOpen && selectedTreeAnchor" :docked="streetViewDocked"
    :position="{ lat: selectedTreeAnchor[1], lng: selectedTreeAnchor[0] }" @close="streetViewOpen = false" />
  <CheckinDialog
    v-if="checkinDialog"
    :tree-id="checkinDialog.treeId"
    :tree-lat="checkinDialog.lat"
    :tree-lng="checkinDialog.lng"
    :species="checkinDialog.species"
    :tree-form="checkinDialog.treeForm"
    :dbh-inches="checkinDialog.dbhInches"
    :plant-year="checkinDialog.plantYear"
    :review-flag="checkinDialog.reviewFlag"
    :tree-name="selectedTree?.tree_id === checkinDialog.treeId ? selectedTree.notable_name : null"
    :significance="selectedTree?.tree_id === checkinDialog.treeId ? selectedTree.significance : null"
    :initial-mode="checkinDialog.mode"
    :city="selectedCity"
    :remote-correction="!simplified"
    :docked="streetViewDocked"
    @close="checkinDialog = null"
    @success="handleCheckinSuccess"
  />
</template>

<script setup lang="ts">
import { useTheme } from '../composables/useTheme'
import { basemapStyleUrl, bindMapTheme } from '../composables/mapTheme'

import { ref, shallowRef, onMounted, onUnmounted, onActivated, onDeactivated, watch, computed, nextTick } from 'vue'
import maplibregl from 'maplibre-gl'
import { useFlyTo } from '../composables/useFlyTo'
import { useMapScope } from '../composables/useMapScope'
import { COUNTRY_ZOOM, countryAt, countryView } from '../lib/countries'
import { useMapData, CITY_CONFIG, closestCityTo, haversineKm, mapQueryFor, type CityCode } from '../composables/useMapData'
import { getCityBiome, getCityEcoregionId } from '../composables/dashboardContextSource'
import { useRoute, useRouter } from 'vue-router'
import { useDuckDB } from '../composables/useDuckDB'
import { useMapIntro } from '../composables/useMapIntro'
import { useWelcome } from '../composables/useWelcome'
import { useMapLifecycle } from '../composables/useMapLifecycle'
import { useMapLayers, TREES_SOURCE_MAXZOOM, addLandmarkLayer, removeLandmarkLayer, registerLandmarkEyeIcon, treeCircleLayerIds, treeHeatLayerIds, treeSourceFeatureCount } from '../composables/useMapLayers'
import { useLandmarkData } from '../composables/useLandmarkData'
import { addCityMarkers, updateCityMarkersSelected, removeCityMarkers, bindCityMarkerInteractions } from '../composables/useGlobeCityMarkers'
import { useMapIntroAnimation, INTRO_START_ZOOM, INTRO_START_BEARING, INTRO_END_BEARING, INTRO_END_ZOOM } from '../composables/useMapIntroAnimation'
import { resolveBootstrapCity } from '../composables/bootstrapCity'
import { useIsMobile } from '../composables/useIsMobile'
import { chooseFullDetail, markMapLoadSettled, markMapLoadStarted, resolveMapWindow } from '../composables/useMapWindow'
import CitySelector from './CitySelector.vue'
import MapCompass from './MapCompass.vue'
import MapFetchIndicator from './MapFetchIndicator.vue'
import MapLoadProgress from './MapLoadProgress.vue'
import { NEARBY_LOAD_STEPS, nearbyLoadStepIndex } from '../lib/loadProgress'
import CheckinDialog from './CheckinDialog.vue'
import StreetViewDialog from './StreetViewDialog.vue'
import { isUnconfirmedPrediction } from '../data/dataSources'
import { loadTreeReview, reviewNote, type ReviewFlag, type TreeReview } from '../lib/treeReview'
import { firebaseAvailable } from '../lib/firebase'
import {
  getTreeCheckinStats,
  getTreePhotos,
  type TreeCheckinStats,
  type TreePhotos,
} from '../composables/useSubmissions'
import { formatDataSource } from '../data/dataSources'
import { speciesSentinel } from '../data/species'
import { plantYearFrom } from '../lib/badges'
import { formatPlantDate, formatTreeAge } from '../lib/plantDate'
import { drawSpriteRadar } from '../lib/spriteRadar'
import {
  acquireSharedPositionWatch,
  getGeolocationPermissionState,
  refreshSharedPosition,
} from '../lib/geo'
import { THINKING_PHRASES } from '../constants/loadingPhrases'
import { CROWN_ZOOM_START, validTreeHeight } from '../lib/treeCrowns'
import { resolveTreeScale } from '../lib/treeScale'
import TreeScaleFigure from './TreeScaleFigure.vue'
import { applyMapUrlFilters, DBH_LEGEND, hasMapUrlFilters, MAP_FILTER_FIELDS, readMapColorBy, readMapUrlFilters } from '../lib/mapUrlFilters'
import { dayOfYear, FOLIAGE_LEGEND_NOTE, FOLIAGE_PHASE_LABEL, foliagePhase, localMonths, speciesShadeSql } from '../lib/foliageSeason'
import { MAP_DATE_PARAM, mapDateChoice, parseMapDate } from '../lib/mapDate'
import { notableToken, TREES_AT_TOKEN, UNKNOWN_SHADE_COLOR } from '../workers/cityTables'
import { blockKey, bookmarkAt, directoryIndex, NO_CITY, type WorldDirectory } from '../workers/worldBlocks'
import { windowFloorAt } from '../workers/cityWindow'

const { resolvedTheme } = useTheme()
let releaseMapTheme: (() => void) | undefined
let mapResizeObserver: ResizeObserver | undefined

const props = defineProps<{
  simplified?: boolean
  nearbyLocation?: { lat: number; lng: number } | null
}>()
let disposed = false
// False while App.vue's KeepAlive holds the map behind another tab.
let mapActive = true
const loadMode = props.nearbyLocation ? 'nearby' : 'explore'
performance.mark(`trees:${loadMode}:start`)

// --- Refs ---

const mapContainer = ref<HTMLDivElement>()
const mapRef = shallowRef<maplibregl.Map | null>(null)
const zoomLevel = ref(13)
const mapBearing = ref(0)
const mapError = ref<string | null>(null)
const nearbyEmpty = ref(false)
const {
  phase: lifecyclePhase,
  requestedCity: lifecycleRequestedCity,
  renderedCity: lifecycleRenderedCity,
  showLoadingOverlay,
  initialize: lifecycleInitialize,
  requestCity: lifecycleRequestCity,
  currentSnapshot: lifecycleCurrentSnapshot,
  startLoading: lifecycleStartLoading,
  commitContextCity: lifecycleCommitContextCity,
  tilesLoaded: lifecycleTilesLoaded,
  introFinished: lifecycleIntroFinished,
  startCitySwitch: lifecycleStartCitySwitch,
  citySwitchReady: lifecycleCitySwitchReady,
  adoptCity: lifecycleAdoptCity,
  matches: lifecycleMatches,
  forceReady: lifecycleForceReady,
} = useMapLifecycle()
const introActive = ref(!props.simplified)
const tileRefreshing = ref(false)
const tileRefreshMessage = ref(THINKING_PHRASES[0])
let tileRefreshInterval: ReturnType<typeof setInterval> | null = null

function startTileRefreshMessage() {
  let idx = Math.floor(Math.random() * THINKING_PHRASES.length)
  tileRefreshMessage.value = THINKING_PHRASES[idx]
  tileRefreshing.value = true
  tileRefreshInterval = setInterval(() => {
    idx = (idx + 1) % THINKING_PHRASES.length
    tileRefreshMessage.value = THINKING_PHRASES[idx]
  }, 2500)
}

function stopTileRefreshMessage() {
  tileRefreshing.value = false
  if (tileRefreshInterval != null) {
    clearInterval(tileRefreshInterval)
    tileRefreshInterval = null
  }
}

const { setIntroComplete } = useMapIntro()
if (props.simplified) setIntroComplete()

let mapInitStartedAt = 0
let mapQueryChangedAt = 0
let firstTreesSourceLoadedLogged = false
let firstMapIdleAfterPublishLogged = false
let treeInteractionsBound = false
let lastIconDebugAt = 0
let prewarmStartedForRevision = -1
let activeLandmarkPopup: maplibregl.Popup | null = null
let popupRequestToken = 0
let landmarkInteractionsBound = false
let globeMarkersBound = false
let zoomControlLabelEl: HTMLDivElement | null = null
let pendingSwoopFlyTimeout: number | null = null
let releaseSharedPositionWatch: (() => void) | null = null
const lastVisibleRangeSigByZoom = new Map<number, string>()
const introLockedRangeByZoom = new Map<number, { minX: number; maxX: number; minY: number; maxY: number }>()

const INITIAL_TILE_PREFETCH_SCALE = 3.5
const SCROLL_WHEEL_ZOOM_RATE = 1 / 5800
const SCROLL_ZOOM_RATE = 1 / 400
const WASD_ACCEL = 3
const WASD_MAX_SPEED = 22
const WASD_FRICTION = 0.82
// A fingertip covers far more than a close-up tree circle, so a mobile tap
// takes the nearest tree within this many pixels instead of the exact pixel.
const TREE_TAP_RADIUS_PX = 22
const MAP_TAP_RING_MS = 650
const COMPASS_SWOOP_MS = 1600

const WASD_DIRS: Record<string, [number, number]> = {
  w: [0, -1],
  a: [-1, 0],
  s: [0, 1],
  d: [1, 0],
}

// --- Composables ---

const { openWelcome } = useWelcome()

const {
  query: duckQuery,
  preWarmForCity,
  ensureTileProtocolRegistered,
  setTileQuery,
  setPublishedTreeIdFilterSql,
  setColorOverrideSql,
  setTreeRule,
  setSpeciesShadeSql,
  setFoliageDate,
  setDbhColors,
  getWorldDirectory,
  setCityContext,
  setWindowPolicy,
  ensureWindowAt,
  setViewportZoom,
  setViewportCenter,
  setVisibleTileRange,
  prefetchVisibleTilesAtZoom,
  prewarmLodCaches,
  setAutoTileFetchEnabled,
  invalidateTileCaches,
  workerDistinctColors,
  workerColorLabelMap,
  dbPopulatedMs,
  dbTreeCount,
  initStage,
  windowLoadsActive,
  cityContextPending,
} = useDuckDB()

// Every layout holds only the ground near the camera (the worker reads the
// world's blocks as the camera reaches them). A phone's hold is tight and
// its map cannot zoom out past a floor (useMapWindow.ts); null leaves the
// worker its desktop budget. Decided once, before the first load.
const mapWindow = resolveMapWindow(!!props.simplified && useIsMobile().isMobile.value)
setWindowPolicy(mapWindow?.policy ?? null)
const windowNoticeDismissed = ref(false)
const floorHintVisible = ref(false)
let floorHintShown = false
/** Set while the city-switch flight has lifted the floor (followWindowFloor). */
let windowFlight = false
let floorHintTimer: ReturnType<typeof setTimeout> | null = null
let loadSettleTimer: ReturnType<typeof setTimeout> | null = null

/** Mark a city load as running, for the reload check on the next visit. */
function markWindowLoadStarted() {
  if (!mapWindow) return
  if (loadSettleTimer) clearTimeout(loadSettleTimer)
  markMapLoadStarted()
}

const { landmarks } = useLandmarkData()
const { target: flyToTarget, flyTo } = useFlyTo()
const { setActiveCountry, pendingCountryView } = useMapScope()
const route = useRoute()
const router = useRouter()

// A URL that arrives with `?tree=` opens on that tree: the desktop skips its
// intro, and both layouts jump to the tree instead of flying (see the tree
// deep links below). Consumed by the first landing.
let pendingInstantDeepLink: string | null = readRouteTreeId(route.query.tree)
if (pendingInstantDeepLink) introActive.value = false
// The desktop hides the basemap until its camera is on the linked tree, so the
// city centre never shows first. Lifted once the camera is placed, or once the
// link is resolved some other way (no such tree, a failed lookup, an error).
const placingDeepLinkCamera = ref(!!pendingInstantDeepLink && !props.simplified)
const {
  selectedCity,
  currentMapQuery,
  publishedTreeIdFilterSql,
  colorOverrideSql,
  publishedTreeRule,
  colorLabelMap,
  mapQueryRevision,
  userLocation,
  initialUserCityDetectionDone,
  setUserLocation,
  commitResolvedCity,
  markInitialUserCityDetectionDone,
  clearColorOverride,
  clearMapTreeIdFilter,
} = useMapData()

const urlFilters = computed(() => readMapUrlFilters(route.query))
const hasUrlFilters = computed(() => hasMapUrlFilters(urlFilters.value))
const activeUrlFilters = computed(() => MAP_FILTER_FIELDS
  .filter(field => urlFilters.value[field].length)
  .map(field => ({ name: field === 'species' ? 'Species' : 'Genus', values: urlFilters.value[field] })))
const mapColorBy = computed(() => readMapColorBy(route.query, urlFilters.value))
const effectiveMapQuery = computed(() => applyMapUrlFilters(mapQueryFor(currentMapQuery.value, selectedCity.value), urlFilters.value))
// The map's date: today, or the route's `?date=YYYY-MM-DD` (the debug panel sets it), so a
// link can show the map in another season. The crowns read it from lib/mapDate.
const mapDateParam = computed(() => {
  const value = route.query[MAP_DATE_PARAM]
  return parseMapDate(value) ? String(value).trim() : null
})
watch(mapDateParam, (value, previous) => {
  mapDateChoice.value = value
  // The first run is setup's, before the layers exist.
  if (previous !== undefined && value !== previous) redrawCrowns()
}, { immediate: true })

function chooseMapDate(value: string | null) {
  const query = { ...route.query }
  if (value && parseMapDate(value)) query[MAP_DATE_PARAM] = value
  else delete query[MAP_DATE_PARAM]
  void router.replace({ query })
}

// The day the leaf-shade mode paints; each tree's phase is its own (lib/foliageSeason), the legend
// names the one most of the city's trees are in (cityConfig centres are [lng, lat]).
const foliageDate = computed(() => parseMapDate(mapDateParam.value) ?? new Date())
const cityLatitude = computed(() => CITY_CONFIG[mapDisplayCity.value].center[1])
const foliageDay = computed(() => dayOfYear(foliageDate.value))
const foliagePhaseNow = computed(() => foliagePhase(foliageDate.value, cityLatitude.value))
// The trunk scheme is a rule over the row, so it colours trees paged in later; a chat override wins outright.
// The chat's colours, from a published list or a standing rule.
const customColors = computed(() => !!colorOverrideSql.value || !!publishedTreeRule.value?.color)
// What the chat has narrowed the map to: a rule that follows the camera, one bounded answer, or nothing.
const chatScope = computed(() => publishedTreeRule.value ? 'rule' : publishedTreeIdFilterSql.value ? 'answer' : null)
const dbhColors = computed(() => !customColors.value && mapColorBy.value === 'dbh')
// The leaf-shade scheme is a per-species table under any override, not a per-tree one.
const speciesShadeQuery = computed(() => mapColorBy.value === 'foliage' ? speciesShadeSql() : null)

/** Everything the worker is configured with: what a change in must redraw the trees. */
function mapConfigSignature(): string {
  return JSON.stringify([effectiveMapQuery.value, publishedTreeIdFilterSql.value, colorOverrideSql.value, publishedTreeRule.value, dbhColors.value, speciesShadeQuery.value, foliageDay.value])
}
let configuredSignature: string | null = null

// Worker configuration mutates shared SQL tables. Serialize changes and skip
// superseded requests so rapid Back/Forward cannot restore an older scope.
let workerConfigRevision = 0
let workerConfiguration: Promise<boolean> = Promise.resolve(true)
function configureMapQuery(): Promise<boolean> {
  const revision = ++workerConfigRevision
  const current = () => !disposed && revision === workerConfigRevision
  const next = workerConfiguration.catch(() => false).then(async () => {
    if (!current()) return false
    const query = effectiveMapQuery.value
    const filterSql = publishedTreeIdFilterSql.value
    const colorSql = colorOverrideSql.value
    const rule = publishedTreeRule.value
    const dbh = dbhColors.value
    configuredSignature = mapConfigSignature()
    await setFoliageDate(foliageDate.value)
    if (!current()) return false
    await setSpeciesShadeSql(speciesShadeQuery.value)
    if (!current()) return false
    await setDbhColors(dbh)
    if (!current()) return false
    await setColorOverrideSql(colorSql)
    if (!current()) return false
    await setTileQuery(query)
    if (!current()) return false
    await setPublishedTreeIdFilterSql(filterSql)
    if (!current()) return false
    // Last: a rule takes the filter and colour tables over from a published list.
    await setTreeRule(rule ? { sql: rule.sql, color: rule.color } : null)
    return current()
  })
  workerConfiguration = next
  return next
}

function clearUrlFilters() {
  const query: Record<string, string | null | (string | null)[]> = { ...route.query, mode: 'explore' }
  for (const field of MAP_FILTER_FIELDS) delete query[`filter.${field}`]
  delete query.colorBy
  void router.push({ query })
}

function changeMapColor(event: Event) {
  if (customColors.value) clearColorOverride()
  void router.push({ query: { ...route.query, colorBy: (event.target as HTMLSelectElement).value } })
}

function readRouteCity(value: unknown): CityCode | null {
  const city = Array.isArray(value) ? value[0] : value
  return typeof city === 'string' && city in CITY_CONFIG ? (city as CityCode) : null
}

// Initialise city from URL on first load.
const initialRouteCity = readRouteCity(route.query.city)
lifecycleStartLoading(lifecycleInitialize(initialRouteCity ?? selectedCity.value))

const mapDisplayCity = computed((): CityCode => (lifecycleRequestedCity.value ?? selectedCity.value) as CityCode)
const introCenterRef = computed((): [number, number] => CITY_CONFIG[mapDisplayCity.value].center)

// --- Computed ---

const displayError = computed(() => mapError.value)
const isInitialLoading = computed(() => showLoadingOverlay.value)
// Near Me's first load, step by step; the corner leaf for every fetch after it.
const nearbyLoadStep = computed(() => nearbyLoadStepIndex({
  initStage: initStage.value,
  cityContextPending: cityContextPending.value,
  cityContextLoaded: dbPopulatedMs.value != null,
}))
const fetchingTrees = computed(() => windowLoadsActive.value > 0 && !isInitialLoading.value && !tileRefreshing.value && !displayError.value)
// The compass is always on screen and always tracks the live bearing, but while a
// scripted camera move owns the camera (intro sweep, globe swoop, city switch)
// its buttons are inert — a mid-flight easeTo would fight the animation.
const cameraLocked = computed(() => introActive.value || lifecyclePhase.value !== 'ready')

const activeHeatmapColors = computed(() => {
  return workerDistinctColors.value.length > 0 ? workerDistinctColors.value : []
})

// Legend: prefer agent-provided colorLabelMap, fall back to worker's.
// Color keys may be SQL-escaped by the agent (e.g. _RRGGBB, char_43_RRGGBB, u_0023RRGGBB).
// Normalize by extracting the trailing 6 hex digits; drop entries with no valid hex tail.
const legendEntries = computed(() => {
  // Leaf shades are one hex per species, not categories: only the grey gets a swatch.
  const labelMap = customColors.value
    ? colorLabelMap.value ?? workerColorLabelMap.value
    : mapColorBy.value === 'dbh' ? DBH_LEGEND
      : mapColorBy.value === 'foliage' ? { [UNKNOWN_SHADE_COLOR]: FOLIAGE_LEGEND_NOTE } : workerColorLabelMap.value
  if (!labelMap || Object.keys(labelMap).length === 0) return []
  return Object.entries(labelMap).flatMap(([rawColor, label]) => {
    const m = rawColor.match(/([0-9a-fA-F]{6})$/i)
    if (!m) return []
    return [{ color: '#' + m[1], label }]
  })
})

// --- Utilities ---

function nowMs(): number {
  return typeof performance !== 'undefined' ? performance.now() : Date.now()
}

function isWebGLSupported(): boolean {
  try {
    const canvas = document.createElement('canvas')
    return !!(canvas.getContext('webgl') || canvas.getContext('experimental-webgl'))
  } catch {
    return false
  }
}

function isIconLayerDebugEnabled(): boolean {
  if (typeof window === 'undefined') return false
  return window.location.search.includes('debugIcons=1')
}

function logIconLayerDebug(message: string, payload: Record<string, unknown>) {
  if (!isIconLayerDebugEnabled()) return
  console.info(`[IconLayer] ${message}`, payload)
}

function logIconLayerSnapshot(reason: string) {
  if (!mapRef.value || !isIconLayerDebugEnabled()) return
  const now = Date.now()
  if (now - lastIconDebugAt < 400) return
  lastIconDebugAt = now
  const zoom = mapRef.value.getZoom()
  const iconLayerExists = !!mapRef.value.getLayer('trees-icon')
  const circleLayers = treeCircleLayerIds(mapRef.value)
  const heatLayers = treeHeatLayerIds(mapRef.value)
  const circleLayerExists = circleLayers.length > 0
  const heatLayerExists = heatLayers.length > 0
  const iconFeatures = iconLayerExists ? ((mapRef.value.getLayer('trees-icon') as unknown as { implementation?: { trees: readonly unknown[] } }).implementation?.trees.length ?? 0) : 0
  const circleFeatures = circleLayerExists ? mapRef.value.queryRenderedFeatures(undefined, { layers: circleLayers }).length : 0
  const heatFeatures = heatLayerExists ? mapRef.value.queryRenderedFeatures(undefined, { layers: heatLayers }).length : 0
  logIconLayerDebug('snapshot', {
    reason,
    zoom: Number(zoom.toFixed(2)),
    iconLayerExists, circleLayerExists, heatLayerExists,
    iconFeatures, circleFeatures, heatFeatures,
    circleOpacity: circleLayerExists ? mapRef.value.getPaintProperty(circleLayers[0], 'circle-opacity') : null,
  })
}

function setMapInteractions(enabled: boolean) {
  if (!mapRef.value) return
  const action = enabled ? 'enable' : 'disable'
  mapRef.value.boxZoom[action]()
  mapRef.value.doubleClickZoom[action]()
  mapRef.value.dragPan[action]()
  mapRef.value.dragRotate[action]()
  mapRef.value.keyboard[action]()
  mapRef.value.scrollZoom[action]()
  mapRef.value.touchZoomRotate[action]()
  mapRef.value.touchPitch[action]()
  if (mapWindow) lockWindowRotation(mapRef.value)
}

/**
 * A windowed map stays north-up: the window covers the screen at the floor
 * zoom, and a rotated screen's corners reach a fifth further out.
 */
function lockWindowRotation(map: maplibregl.Map) {
  map.dragRotate.disable()
  map.touchZoomRotate.disableRotation()
  map.keyboard.disableRotation()
}

function jumpMapToCity(city: CityCode) {
  if (!mapRef.value) return
  mapRef.value.stop()
  mapRef.value.jumpTo({
    center: props.nearbyLocation && city === initialRouteCity
      ? [props.nearbyLocation.lng, props.nearbyLocation.lat] : CITY_CONFIG[city].center,
    zoom: props.nearbyLocation && city === initialRouteCity ? 17 : props.simplified ? 13 : INTRO_START_ZOOM,
    pitch: props.simplified ? 0 : 60,
    bearing: props.simplified ? INTRO_END_BEARING : INTRO_START_BEARING,
  })
}

// --- Viewport tracking ---

function computeVisibleTileRangeForZoom(z: number): { minX: number; maxX: number; minY: number; maxY: number } | null {
  if (!mapRef.value) return null
  const bounds = mapRef.value.getBounds()
  const clampLat = (lat: number) => Math.max(-85.05112878, Math.min(85.05112878, lat))
  const n = Math.pow(2, z)
  const lonToTileX = (lon: number) => Math.floor(((lon + 180) / 360) * n)
  const latToTileY = (lat: number) => {
    const latRad = (clampLat(lat) * Math.PI) / 180
    return Math.floor(((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * n)
  }
  const minX = Math.max(0, Math.min(n - 1, lonToTileX(bounds.getWest())))
  const maxX = Math.max(0, Math.min(n - 1, lonToTileX(bounds.getEast())))
  const minY = Math.max(0, Math.min(n - 1, latToTileY(bounds.getNorth())))
  const maxY = Math.max(0, Math.min(n - 1, latToTileY(bounds.getSouth())))
  return { minX, maxX, minY, maxY }
}

function ensureZoomControlLabel() {
  if (!mapRef.value) return
  if (zoomControlLabelEl?.isConnected) return
  const container = mapRef.value.getContainer()
  const zoomIn = container.querySelector('.maplibregl-ctrl-zoom-in') as HTMLButtonElement | null
  const zoomOut = container.querySelector('.maplibregl-ctrl-zoom-out') as HTMLButtonElement | null
  if (!zoomIn || !zoomOut) return
  const ctrlGroup = zoomIn.parentElement
  if (!ctrlGroup) return
  let label = ctrlGroup.querySelector('.maplibregl-ctrl-zoom-level') as HTMLDivElement | null
  if (!label) {
    label = document.createElement('div')
    label.className = 'maplibregl-ctrl-icon maplibregl-ctrl-zoom-level'
    label.setAttribute('aria-hidden', 'true')
    zoomIn.insertAdjacentElement('afterend', label)
  }
  zoomControlLabelEl = label
  zoomControlLabelEl.textContent = zoomLevel.value.toFixed(2)
}

function updateZoomLevel() {
  if (!mapRef.value) return
  zoomLevel.value = mapRef.value.getZoom()
  mapBearing.value = mapRef.value.getBearing()
  updateTreeCardPosition()
  ensureZoomControlLabel()
  if (zoomControlLabelEl) zoomControlLabelEl.textContent = zoomLevel.value.toFixed(2)

  setViewportZoom(zoomLevel.value)
  const c = mapRef.value.getCenter()
  setViewportCenter(c.lng, c.lat)

  const clampLat = (lat: number) => Math.max(-85.05112878, Math.min(85.05112878, lat))
  const bounds = mapRef.value.getBounds()

  const computeRangeForZoom = (z: number) => {
    const n = Math.pow(2, z)
    const lonToTileX = (lon: number) => Math.floor(((lon + 180) / 360) * n)
    const latToTileY = (lat: number) => {
      const latRad = (clampLat(lat) * Math.PI) / 180
      return Math.floor(((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * n)
    }
    let minX = Math.max(0, Math.min(n - 1, lonToTileX(bounds.getWest())))
    let maxX = Math.max(0, Math.min(n - 1, lonToTileX(bounds.getEast())))
    let minY = Math.max(0, Math.min(n - 1, latToTileY(bounds.getNorth())))
    let maxY = Math.max(0, Math.min(n - 1, latToTileY(bounds.getSouth())))

    if (introActive.value && z >= 15) {
      const locked = introLockedRangeByZoom.get(z)
      if (locked) {
        minX = locked.minX; maxX = locked.maxX; minY = locked.minY; maxY = locked.maxY
      } else {
        introLockedRangeByZoom.set(z, { minX, maxX, minY, maxY })
      }
    }

    // Expanding range during intro can create excessive tile churn.
    // Only apply wide prefetch once intro ends.
    if (isInitialLoading.value && !introActive.value && !props.nearbyLocation && !pendingInstantDeepLink) {
      const width = Math.max(1, maxX - minX + 1)
      const height = Math.max(1, maxY - minY + 1)
      const extraX = Math.ceil((width * (INITIAL_TILE_PREFETCH_SCALE - 1)) / 2)
      const extraY = Math.ceil((height * (INITIAL_TILE_PREFETCH_SCALE - 1)) / 2)
      minX = Math.max(0, minX - extraX)
      maxX = Math.min(n - 1, maxX + extraX)
      minY = Math.max(0, minY - extraY)
      maxY = Math.min(n - 1, maxY + extraY)
    }
    return { minX, maxX, minY, maxY }
  }

  // floor, not round: MapLibre floors the camera zoom to pick the displayed
  // tile level (zoom 15.7 renders z15 tiles), and the visible range we report
  // to the worker must track the tile level actually on screen.
  const z = Math.floor(mapRef.value.getZoom())
  const sourceZ = Math.min(TREES_SOURCE_MAXZOOM, z)
  // The resident desktop layer has no tiles to range or prefetch.
  if (sourceZ >= 13 && sourceZ <= 20 && !treesResident()) {
    const candidateZooms = new Set<number>([sourceZ])
    if (introActive.value && sourceZ >= 15) {
      // Intro path is zoom-out: prefetch current + next-coarser LOD only.
      candidateZooms.add(Math.max(15, sourceZ - 1))
    }
    for (const targetZoom of candidateZooms) {
      if (targetZoom < 13 || targetZoom > 20) continue
      const { minX, maxX, minY, maxY } = computeRangeForZoom(targetZoom)
      const rangeSig = `${targetZoom}:${minX}-${maxX}:${minY}-${maxY}`
      if (rangeSig !== lastVisibleRangeSigByZoom.get(targetZoom)) {
        lastVisibleRangeSigByZoom.set(targetZoom, rangeSig)
        setVisibleTileRange(targetZoom, minX, maxX, minY, maxY)
        if (introActive.value && targetZoom >= 15) {
          void prefetchVisibleTilesAtZoom(targetZoom, { minX, maxX, minY, maxY })
            .then((status) => { recordIntroPrefetchStatus(targetZoom, status) })
            .catch((err) => { console.warn('[Perf] map:intro-prefetch:failed', { z: targetZoom, err }) })
        }
      }
      if (targetZoom === sourceZ && isInitialLoading.value) {
        const tilesVisible = Math.max(1, (maxX - minX + 1) * (maxY - minY + 1))
        logIconLayerDebug('initial-visible-tiles', { z: targetZoom, minX, maxX, minY, maxY, tilesVisible })
      }
    }
  }

  logIconLayerSnapshot('zoom/move')
}

// --- Layer management ---

const {
  addTreeLayers, applyColorToLayers, forceTreesTileRefetchPass, pickCrownSprite, renderedTreeSprites,
  treesResident, residentTreeCount, residentViewSettled, pickResidentTree, spriteStats, spriteRadar, setSpriteLimit, setSpriteDistance, redrawCrowns,
} = useMapLayers({
  map: mapRef,
  simplified: props.simplified ?? false,
  activeHeatmapColors,
  mapQueryRevision,
  onResidentTreesLoaded: () => onTreesFirstLoaded(),
})

// Desktop debug readout, off unless toggled from the map's lower-left controls: frame rate,
// resident dots, and the sprite layer (drawn against its cap, reach and the distance cull, query and upload time).
// The choice persists per browser; the toggle shows even during the loading overlay, so a readout
// left on can always be switched off.
const MAP_DEBUG_KEY = 'sf_trees_map_debug'
const mapDebugOn = ref(readMapDebug())
const spriteDebug = ref('')
let spriteDebugTimer: ReturnType<typeof setInterval> | undefined
let fpsRafId: number | null = null
let frameTimes: number[] = []

function readMapDebug(): boolean {
  try { return localStorage.getItem(MAP_DEBUG_KEY) === '1' } catch { return false }
}

const radarCanvas = ref<HTMLCanvasElement | null>(null)

// The sprite cap, from the debug panel: left alone it adjusts itself to what batches cost
// (lib/spriteBudget.ts). A fixed cap holds until Auto is chosen again, and is kept for this browser.
// The distance cull, off by default, ends the sprites that far along the ground whatever the cap.
const SPRITE_LIMIT_CHOICES = [4096, 8192, 16384, 32768, 65536, 131072]
const spriteLimitChoice = ref<string>('auto')

const SPRITE_DISTANCE_CHOICES = [1000, 1500, 2000, 3000, 4000, 6000]
const spriteDistanceChoice = ref<string>('off')

function chooseSpriteDistance(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  spriteDistanceChoice.value = value
  setSpriteDistance(value === 'off' ? null : Number(value))
}

function chooseSpriteLimit(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  spriteLimitChoice.value = value
  setSpriteLimit(value === 'auto' ? null : Number(value))
}

function frame(now: number, last = now) {
  frameTimes.push(now - last)
  if (frameTimes.length > 120) frameTimes.shift()
  const radar = radarCanvas.value ? spriteRadar() : null
  if (radar) drawSpriteRadar(radarCanvas.value!, radar)
  fpsRafId = requestAnimationFrame((next) => frame(next, now))
}

function updateSpriteDebug() {
  const sorted = frameTimes.slice(1).sort((a, b) => a - b)
  const p95 = sorted.length ? sorted[Math.floor(sorted.length * 0.95)] : 0
  const avg = sorted.length ? sorted.reduce((a, b) => a + b, 0) / sorted.length : 0
  const frames = avg ? `${Math.round(1000 / avg)} fps · p95 ${p95.toFixed(0)} ms` : ''
  const dots = `dots ${(residentTreeCount() ?? 0).toLocaleString()}`
  const s = spriteStats()
  if (!s) { spriteDebug.value = `${frames} · ${dots}`; return }
  // The layer read a fixed cap from this browser's storage, or the panel set one.
  spriteLimitChoice.value = s.auto ? 'auto' : String(s.cap)
  spriteDistanceChoice.value = s.distance ? String(s.distance) : 'off'
  const reach = Number.isFinite(s.reach) ? `${Math.round(s.reach)} m` : 'all'
  const cap = `${s.cap.toLocaleString()}${s.auto ? ` auto, ceiling ${s.ceiling.toLocaleString()}${s.stepDown ? `, stepping to ${s.stepDown.toLocaleString()} on turn/travel` : ''}` : ' fixed'}`
  spriteDebug.value = `${frames} · ${dots} · sprites ${s.drawn.toLocaleString()} / ${cap}${s.drawn >= s.cap ? ' CAPPED' : ''}`
    + ` · reach ${reach} (cull ${s.distance ? `${s.distance} m` : 'off'}) · query ${s.lastQueryMs.toFixed(0)} ms (sql ${s.lastSqlMs.toFixed(0)}, build ${s.lastBuildMs.toFixed(0)})`
    + ` · upload ${s.lastUploadMs.toFixed(1)} ms${s.inFlight ? ' …' : ''}`
    + ` · ${s.queries} queries, ${s.discarded} discarded`
}

function stopMapDebug() {
  clearInterval(spriteDebugTimer)
  spriteDebugTimer = undefined
  if (fpsRafId !== null) { cancelAnimationFrame(fpsRafId); fpsRafId = null }
  frameTimes = []
  spriteDebug.value = ''
}

watch(mapDebugOn, (on) => {
  try { localStorage.setItem(MAP_DEBUG_KEY, on ? '1' : '0') } catch { /* private mode */ }
  stopMapDebug()
  if (!on || props.simplified) return
  fpsRafId = requestAnimationFrame((now) => frame(now))
  spriteDebugTimer = setInterval(updateSpriteDebug, 250)
}, { immediate: true })

// --- Intro animation ---

const { loadingMessage, runIntroZoomOut, cancelIntro, runGlobeSwoopTo, recordIntroPrefetchStatus } = useMapIntroAnimation({
  map: mapRef,
  simplified: props.simplified ?? false,
  introActive,
  introLockedRangeByZoom,
  introCenter: introCenterRef,
  setIntroComplete,
  onIntroFinished: lifecycleIntroFinished,
  setAutoTileFetchEnabled,
  setVisibleTileRange,
  prefetchVisibleTilesAtZoom,
  updateZoomLevel,
  computeVisibleTileRangeForZoom,
  setMapInteractions,
  renderedTreeSprites,
  treesResident: () => treesResident() && (residentTreeCount() ?? 0) > 0,
})

// --- Tree popup ---

interface PopupTreeRow {
  tree_id: string
  /** The inventory's city code: whose notable file holds this tree's text. */
  city: string | null
  /** The species' common name, else the scientific one (the projection's display_name). */
  display_name: string | null
  /** True on a tree with a proper name or a significance blurb; its text comes from the notable file. */
  notable: boolean | null
  /** The tree's own name ("Il Platano di Villa Litta"), from the notable file. */
  notable_name?: string | null
  /** Why it is notable, and where that came from (a URL or a register's code). */
  significance?: string | null
  significance_source?: string | null
  species: string | null
  /** The cultivated selection, e.g. 'Tina' -- a property of this tree, not of the species. */
  cultivar: string | null
  plant_date: string | number | null
  dbh: number | null
  /** Observed crown spread in metres, where a source recorded one; null for most trees. */
  crown_width_m: number | null
  /** Best known height in metres: the inventory's recorded height, else a LIDAR survey's crown. */
  height_m: number | null
  /** The allometric height from the trunk diameter; null where nothing to size from. */
  predicted_height_m: number | null
  /** The allometric crown spread the map draws where none was recorded. */
  predicted_crown_width_m: number | null
  tree_form: string | null
  ecological_fit: string | null
  is_evergreen: boolean | null
  mature_height_min_ft: number | null
  mature_height_max_ft: number | null
  canopy_spread_min_ft: number | null
  canopy_spread_max_ft: number | null
  growth_rate: string | null
  lifespan_min_years: number | null
  lifespan_max_years: number | null
  drought_tolerance: string | null
  water_needs: string | null
  sun_exposure: string[] | null
  bloom_months: number[] | null
  wildlife_value: string | null
  fire_risk: string | null
  description: string | null
  photo_url: string | null
  photo_license: string | null
  photo_attribution: string | null
  trunk_photo_url: string | null
  trunk_photo_license: string | null
  trunk_photo_attribution: string | null
  foliage_colors: string[] | null
  fall_foliage_colors: string[] | null
  trunk_color: string | null
  data_source: string | null
  submission_photo_url: string | null
}

const selectedTree = ref<PopupTreeRow | null>(null)
const selectedTreeHeight = computed(() => selectedTree.value ? formatTreeHeight(selectedTree.value) : null)
const selectedTreeScale = computed(() => selectedTree.value ? resolveTreeScale(selectedTree.value) : null)
const streetViewOpen = ref(false)
watch(() => selectedTree.value?.tree_id, () => { streetViewOpen.value = false })
// Desktop Street View is a panel on the right with the card docked down the
// left, rather than a modal over the anchored card.
const streetViewDocked = computed(() => streetViewOpen.value && !props.simplified)
// Back from the dock the card is anchored again, at its own size.
watch(streetViewDocked, docked => { if (!docked) void nextTick(updateTreeCardPosition) })
const unknownSpecies = computed(() => !selectedTree.value?.species || selectedTree.value.species === 'Unknown')

// A placeholder `species` is not a taxon and has no enrichment row (see
// src/src/data/species.ts). Showing the raw sentinel in the italic
// binomial slot reads as a species called "Unknown", so suppress it there and
// explain the gap where the description would be.
const scientificName = computed(() => {
  const species = selectedTree.value?.species
  return speciesSentinel(species) ? null : (species ?? null)
})

const speciesDescription = computed(() => {
  const tree = selectedTree.value
  if (!tree) return null
  return tree.description ?? speciesSentinel(tree.species)?.note ?? null
})
const selectedTreeAnchor = ref<[number, number] | null>(null)
const selectedTreeScreenPoint = ref<{ x: number; y: number } | null>(null)
const treeCardEl = ref<HTMLElement | null>(null)
const checkinDialog = ref<{
  treeId: string
  lat: number
  lng: number
  species: string | null
  treeForm: string | null
  dbhInches: number | null
  plantYear: number | null
  reviewFlag: ReviewFlag | null
  mode: 'checkin' | 'update' | 'missing'
} | null>(null)

const CHECKIN_MAX_METERS = 50

// Check-ins require a visit. Desktop corrections go through review without GPS.
const canCheckInToSelectedTree = computed(() => {
  if (!props.simplified) return false
  if (!firebaseAvailable) return false
  if (!selectedTreeAnchor.value) return false
  const loc = userLocation.value
  if (!loc) return true
  const [lng, lat] = selectedTreeAnchor.value
  const meters = haversineKm(loc.lat, loc.lng, lat, lng) * 1000
  return meters <= CHECKIN_MAX_METERS
})

function openCheckin(mode: 'checkin' | 'update' | 'missing'): void {
  if (!selectedTree.value || !selectedTreeAnchor.value) return
  const [lng, lat] = selectedTreeAnchor.value
  checkinDialog.value = {
    mode,
    treeId: selectedTree.value.tree_id,
    lat,
    lng,
    species: selectedTree.value.species,
    treeForm: selectedTree.value.tree_form,
    dbhInches: selectedTree.value.dbh,
    plantYear: plantYearFrom(selectedTree.value.plant_date),
    reviewFlag: treeReview.value?.flag ?? null,
  }
}

// --- Public check-in counter on the tree card ---
//
// Best-effort and never blocking: the card renders without it, and a failed
// read (offline, Firebase unconfigured) just leaves the line off.
const checkinStats = ref<TreeCheckinStats | null>(null)
let checkinStatsToken = 0
// Unknown/unavailable counts are not evidence that nobody has checked in.
const showPredictionNote = computed(() => isUnconfirmedPrediction(selectedTree.value?.data_source, checkinStats.value?.count))

// A tree whose recorded values look wrong (lib/treeReview.ts): a note asking
// for a second look, until someone checks in. Best-effort like the counter.
const treeReview = ref<TreeReview | null>(null)
let treeReviewToken = 0
const treeReviewNote = computed(() => reviewNote(treeReview.value, checkinStats.value?.count, selectedTree.value?.dbh))

watch(
  () => [selectedTree.value?.tree_id ?? null, selectedCity.value] as const,
  async ([treeId, city]) => {
    const token = ++treeReviewToken
    treeReview.value = null
    if (!treeId || !city) return
    const review = await loadTreeReview(treeId, city)
    if (token === treeReviewToken) treeReview.value = review
  },
)

watch(
  () => selectedTree.value?.tree_id ?? null,
  async (treeId) => {
    const token = ++checkinStatsToken
    checkinStats.value = null
    if (!treeId || !firebaseAvailable) return
    try {
      const stats = await getTreeCheckinStats(treeId)
      if (token === checkinStatsToken) checkinStats.value = stats
    } catch (err) {
      console.warn('[TreeCard] check-in count unavailable', err)
    }
  },
)

// Reviewed visitor photos, published from check-ins. Same best-effort rules
// as the counter above.
const treePhotos = ref<TreePhotos | null>(null)
const visitorPhotoIndex = ref(0)
let treePhotosToken = 0

watch(
  () => selectedTree.value?.tree_id ?? null,
  async (treeId) => {
    const token = ++treePhotosToken
    treePhotos.value = null
    visitorPhotoIndex.value = 0
    if (!treeId || !firebaseAvailable) return
    try {
      const photos = await getTreePhotos(treeId)
      if (token === treePhotosToken) treePhotos.value = photos
    } catch (err) {
      console.warn('[TreeCard] visitor photos unavailable', err)
    }
  },
)

const visitorPhotoUrl = computed(() => treePhotos.value?.photoUrls[visitorPhotoIndex.value] ?? null)

const visitorPhotoCaption = computed(() => {
  const n = treePhotos.value?.count ?? 0
  return n > 1 ? `Visitor photo · ${n.toLocaleString()} visitor photos` : 'Visitor photo from a check-in'
})

const checkinCountLabel = computed(() => {
  const n = checkinStats.value?.count ?? 0
  if (n === 0) return 'No check-ins yet — be the first'
  return n === 1 ? '1 check-in' : `${n.toLocaleString()} check-ins`
})

function handleCheckinSuccess(mode: 'checkin' | 'update' | 'missing', counted: boolean): void {
  // The dialog stays open on its "done" step; only a check-in that the rules
  // let count (once per person per tree per 20 hours) moves the count.
  if (mode !== 'checkin' || !counted || !checkinDialog.value) return
  if (selectedTree.value?.tree_id !== checkinDialog.value.treeId) return
  const prev = checkinStats.value?.count ?? 0
  checkinStats.value = { count: prev + 1 }
}

// Gap between the card and the map container edge when the anchor is close
// enough that the card would otherwise overflow.
const TREE_CARD_EDGE_MARGIN = 12
// Matches the `translate(-50%, calc(-100% - 18px))` offset in .tree-card.
const TREE_CARD_ANCHOR_GAP = 18

function updateTreeCardPosition(): void {
  if (!mapRef.value || !selectedTreeAnchor.value) {
    selectedTreeScreenPoint.value = null
    return
  }
  const point = mapRef.value.project(selectedTreeAnchor.value)
  selectedTreeScreenPoint.value = clampTreeCardPoint(point.x, point.y)
}

/**
 * The card is absolutely positioned at the tree's screen point and drawn above
 * it. Without clamping, a tree near the top or side of the map pushes the card
 * header — including the close button — outside the viewport, which reads as
 * "the popup didn't open". Keep the whole card inside the map container.
 */
function clampTreeCardPoint(x: number, y: number): { x: number; y: number } {
  const container = mapRef.value?.getContainer()
  const card = treeCardEl.value
  if (!container || !card) return { x, y }

  const { clientWidth: containerWidth, clientHeight: containerHeight } = container
  const halfCard = card.offsetWidth / 2
  const margin = TREE_CARD_EDGE_MARGIN

  const minX = halfCard + margin
  const maxX = containerWidth - halfCard - margin
  const minY = card.offsetHeight + TREE_CARD_ANCHOR_GAP + margin
  const maxY = containerHeight - margin

  return {
    x: maxX >= minX ? Math.min(Math.max(x, minX), maxX) : containerWidth / 2,
    y: maxY >= minY ? Math.min(Math.max(y, minY), maxY) : minY,
  }
}

const treeCardStyle = computed(() => {
  const point = selectedTreeScreenPoint.value
  if (!point || props.simplified || streetViewDocked.value) return {}
  return {
    left: `${point.x}px`,
    top: `${point.y}px`,
  }
})

// Tapping a tree waits on a DuckDB query before the card has anything to
// show, which on a phone reads as the tap being ignored. Acknowledge the tap
// at once: a pulse on the tree and a loading card anchored where the real one
// will open.
const treeCardLoading = ref(false)
// The mobile sheet lives on <body>, outside the kept-alive map, so it has to
// leave with the map when another tab takes the screen.
const mapShown = ref(true)
let treeTapPulseMarker: maplibregl.Marker | null = null

function showTreeTapPulse(coords: [number, number]): void {
  if (!mapRef.value) return
  if (!treeTapPulseMarker) {
    const el = document.createElement('div')
    el.className = 'tree-tap-pulse'
    treeTapPulseMarker = new maplibregl.Marker({ element: el })
  }
  treeTapPulseMarker.setLngLat(coords).addTo(mapRef.value)
}

function hideTreeTapPulse(): void {
  treeTapPulseMarker?.remove()
}

// Every mobile tap leaves a brief ring where it landed, filled on a tree and
// hollow on a miss, so a near miss reads as a miss rather than a dead map.
function showMapTapRing(point: maplibregl.Point, hit: boolean): void {
  const container = mapRef.value?.getContainer()
  if (!container) return
  const ring = document.createElement('div')
  ring.className = hit ? 'map-tap-ring map-tap-ring--hit' : 'map-tap-ring'
  ring.style.left = `${point.x}px`
  ring.style.top = `${point.y}px`
  container.appendChild(ring)
  window.setTimeout(() => ring.remove(), MAP_TAP_RING_MS)
}

function isSelectableTree(feature: maplibregl.MapGeoJSONFeature): boolean {
  const id = feature.properties?.id
  return id != null && id !== '' && id !== 'unkwn'
}

function pickTappedTree(point: maplibregl.Point, layers: string[]): maplibregl.MapGeoJSONFeature | undefined {
  const map = mapRef.value
  if (!map) return undefined
  if (!props.simplified) return map.queryRenderedFeatures(point, { layers })[0]
  const r = TREE_TAP_RADIUS_PX
  let best: maplibregl.MapGeoJSONFeature | undefined
  let bestDistance = r
  for (const feature of map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]], { layers })) {
    if (feature.geometry.type !== 'Point' || !isSelectableTree(feature)) continue
    const distance = map.project(feature.geometry.coordinates as [number, number]).dist(point)
    if (distance <= bestDistance) { best = feature; bestDistance = distance }
  }
  return best
}

function startTreeCardLoading(coords: [number, number]): void {
  showTreeTapPulse(coords)
  selectedTree.value = null
  selectedTreeAnchor.value = coords
  treeCardLoading.value = true
  updateTreeCardPosition()
  void nextTick(() => updateTreeCardPosition())
}

function stopTreeCardLoading(): void {
  treeCardLoading.value = false
  hideTreeTapPulse()
}

function selectTree(row: PopupTreeRow, coords: [number, number]): void {
  stopTreeCardLoading()
  selectedTree.value = row
  if (row.notable && row.city) void loadNotableText(row.tree_id, row.city, popupRequestToken)
  selectedTreeAnchor.value = coords
  syncTreeRoute(row.tree_id)
  updateTreeCardPosition()
  // The card element does not exist yet on the first call, so clamping has no
  // dimensions to work with. Re-run once it has been rendered and measured.
  void nextTick(() => updateTreeCardPosition())
}

/**
 * A notable tree's name and blurb, from the world's notable file: fetched
 * the first time a notable card opens, never on load. The card is already
 * showing; this fills it in.
 */
async function loadNotableText(treeId: string, city: string, requestToken: number): Promise<void> {
  try {
    const { rows } = await duckQuery(
      `SELECT tree_name, significance, significance_source FROM ${notableToken(city)} WHERE tree_id = '${treeId.replace(/'/g, "''")}' LIMIT 1`,
    )
    const current = selectedTree.value
    if (requestToken !== popupRequestToken || current?.tree_id !== treeId || !rows[0]) return
    const text = rows[0] as { tree_name: string | null; significance: string | null; significance_source: string | null }
    selectedTree.value = { ...current, notable_name: text.tree_name, significance: text.significance, significance_source: text.significance_source }
  } catch (e) {
    console.warn('[Tree Card] notable text', e)
  }
}

/** A notable tree's source, when it is a link; a register's code is not shown. */
const notableSourceUrl = computed(() => {
  const source = selectedTree.value?.significance_source
  return source && /^https?:\/\//.test(source) ? source : null
})

function closeTreeCard(): void {
  // Drop any in-flight lookup so it cannot reopen the card it was closed over.
  popupRequestToken++
  stopTreeCardLoading()
  selectedTree.value = null
  selectedTreeAnchor.value = null
  selectedTreeScreenPoint.value = null
  deepLinkInFlight = null
  syncTreeRoute(null)
}

watch(() => JSON.stringify(urlFilters.value), () => {
  if (selectedTree.value) closeTreeCard()
})

// --- Tree deep links: #/?city=USLAX&tree=lax-54642 ---
//
// The selected tree is mirrored into `?tree=` so the address bar is always a
// shareable link to it, and a URL that arrives with `?tree=` set opens that
// tree's card once its city is loaded. The city comes from `?city=` (or the
// usual bootstrap resolution); a tree id is only looked up in the loaded city's
// trees_fast, and an id that is not there drops the param rather than erroring.

function readRouteTreeId(value: unknown): string | null {
  const id = Array.isArray(value) ? value[0] : value
  if (typeof id !== 'string') return null
  const trimmed = id.trim()
  return trimmed && trimmed.length <= 64 ? trimmed : null
}

function syncTreeRoute(treeId: string | null): void {
  if (readRouteTreeId(route.query.tree) === treeId) return
  const query = { ...route.query }
  if (treeId) query.tree = treeId
  else delete query.tree
  void router.replace({ query })
}

// The id whose lookup-and-fly is in progress, so a second trigger (the phase
// watcher and the query watcher can both fire for one navigation) does not
// start a second flight to the same tree.
let deepLinkInFlight: string | null = null

/** Where a tree stands, from the bookmarked city's projection (a phone's window may not hold it yet). */
async function lookupTreeCoords(treeId: string): Promise<[number, number] | null> {
  const safeId = treeId.replace(/'/g, "''")
  const { rows } = await duckQuery(
    `SELECT longitude, latitude FROM trees_published WHERE tree_id = '${safeId}' LIMIT 1`,
  )
  const row = rows[0] as { longitude: number; latitude: number } | undefined
  return row ? [Number(row.longitude), Number(row.latitude)] : null
}

/**
 * The lookup a desktop opened on a tree made before its first trees drew,
 * so the card's open does not ask again. `coords` null: no such tree.
 */
let instantDeepLinkLookup: { city: CityCode; treeId: string; coords: [number, number] | null } | null = null

/**
 * A desktop opened on a tree puts its camera there as soon as the city's
 * projection is readable, before the tree query is set: the first trees it
 * reads and draws are the ones around the tree, not the city centre's.
 */
async function placeCameraOnInstantDeepLink(city: CityCode): Promise<void> {
  const treeId = pendingInstantDeepLink
  if (!treeId || props.simplified || !mapRef.value) return
  try {
    const coords = await lookupTreeCoords(treeId)
    instantDeepLinkLookup = { city, treeId, coords }
    if (!coords || disposed || !mapRef.value || pendingInstantDeepLink !== treeId) return
    mapRef.value.stop()
    mapRef.value.jumpTo({ center: coords, zoom: 17, pitch: 50, bearing: INTRO_END_BEARING })
    placingDeepLinkCamera.value = false
  } catch (e) {
    // openTreeFromRoute asks again once the city is up.
    console.warn('[TreeDeepLink] early lookup failed', e)
  }
}

async function openTreeFromRoute(): Promise<void> {
  const treeId = readRouteTreeId(route.query.tree)
  if (!treeId || !mapRef.value || lifecyclePhase.value !== 'ready') return
  if (selectedTree.value?.tree_id === treeId || deepLinkInFlight === treeId) return
  deepLinkInFlight = treeId
  try {
    const early = instantDeepLinkLookup
    instantDeepLinkLookup = null
    const found = early && early.treeId === treeId && early.city === selectedCity.value
      ? early.coords
      : await lookupTreeCoords(treeId)
    // The URL or the city may have moved on while the query ran.
    if (readRouteTreeId(route.query.tree) !== treeId || deepLinkInFlight !== treeId || !mapRef.value) return
    if (!found) {
      console.warn(`[TreeDeepLink] no tree "${treeId}" in ${selectedCity.value}; dropping ?tree`)
      deepLinkInFlight = null
      // A desktop that skipped its intro for this link is still at the intro's
      // start pose; put it where the intro would have landed.
      if (pendingInstantDeepLink === treeId && !props.simplified) {
        mapRef.value.jumpTo({ center: CITY_CONFIG[mapDisplayCity.value].center, zoom: INTRO_END_ZOOM, bearing: INTRO_END_BEARING })
      }
      syncTreeRoute(null)
      return
    }
    const coords = found
    const map = mapRef.value
    const landed = new Promise<void>((resolve) => { map.once('moveend', () => resolve()) })
    const pose = { center: coords, zoom: 17, pitch: props.simplified ? 0 : 50 }
    // The link the page opened with lands at once; a later ?tree= flies.
    if (pendingInstantDeepLink === treeId) map.jumpTo({ ...pose, bearing: INTRO_END_BEARING })
    else map.flyTo({ ...pose, duration: 1500, essential: true })
    pendingInstantDeepLink = null
    await landed
    if (deepLinkInFlight !== treeId) return
    deepLinkInFlight = null
    if (readRouteTreeId(route.query.tree) !== treeId) return
    await ensureWindowAt(coords[0], coords[1])
    if (readRouteTreeId(route.query.tree) !== treeId) return
    await showTreeCard(
      { type: 'Feature', properties: { id: treeId }, geometry: { type: 'Point', coordinates: coords } },
      coords,
    )
  } catch (e) {
    deepLinkInFlight = null
    console.error('[TreeDeepLink] failed', e)
  } finally {
    if (pendingInstantDeepLink === treeId) pendingInstantDeepLink = null
    placingDeepLinkCamera.value = false
  }
}

// Whatever else becomes of the link, the ground is never hidden for long: an
// error, the link leaving the URL, or a load that outlasts the fallback (the
// city's centre then shows, as it did before the camera was placed early).
if (placingDeepLinkCamera.value) {
  const fallback = setTimeout(() => { placingDeepLinkCamera.value = false }, 20_000)
  const stop = watch(
    [placingDeepLinkCamera, mapError, () => readRouteTreeId(route.query.tree)],
    ([placing, error, treeId]) => {
      if (placing && !error && treeId) return
      placingDeepLinkCamera.value = false
      clearTimeout(fallback)
      stop()
    },
  )
}

/**
 * The desktop's stand-in for the intro when the page opened on a tree: the
 * city has loaded, so unlock the camera, mark the intro done and land on the
 * tree. Resolves once its card is open (or the link was dropped), so the LOD
 * prewarm queues behind the lookup instead of beside it.
 */
async function landOnDeepLink(): Promise<void> {
  introActive.value = false
  setMapInteractions(true)
  setIntroComplete()
  lifecycleIntroFinished()
  await openTreeFromRoute()
}

watch(lifecyclePhase, (phase) => {
  if (phase === 'ready') void openTreeFromRoute()
  // A load counts as survived once the first view has been up a while: the
  // overview's batches are the last allocation the load sets off.
  if (phase === 'ready' && mapWindow) {
    if (loadSettleTimer) clearTimeout(loadSettleTimer)
    loadSettleTimer = setTimeout(markMapLoadSettled, 8000)
    // The first view's floor, before any move asks.
    void followWindowFloor()
  }
})

// A `?tree=` edited in the address bar (or restored by the back button) opens
// that tree; the param disappearing (back button past the selection) closes it.
watch(
  () => route.query.tree,
  (value) => {
    if (!mapActive) return
    if (readRouteTreeId(value)) {
      void openTreeFromRoute()
    } else if (selectedTree.value) {
      closeTreeCard()
    }
  },
)

const MONTH_LABELS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

function formatTitleCase(value: string | null) {
  return value
    ? value.replace(/_/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
    : null
}

function formatRange(min: number | null, max: number | null, unit: string) {
  if (min == null && max == null) return null
  if (min != null && max != null) {
    if (min === max) return `${min} ${unit}`
    return `${min}-${max} ${unit}`
  }
  return `${min ?? max} ${unit}`
}

function formatBloomMonths(months: number[] | null) {
  if (!Array.isArray(months) || months.length === 0) return null
  const normalized = Array.from(
    new Set(
      months
        .filter((value): value is number => Number.isInteger(value) && value >= 1 && value <= 12)
        .sort((a, b) => a - b),
    ),
  )
  if (normalized.length === 0) return null
  if (normalized.length === 12) return 'Year-round'

  const isContiguous = normalized.every((value, index) => {
    if (index === 0) return true
    return value === normalized[index - 1] + 1
  })

  if (isContiguous) {
    const start = MONTH_LABELS[normalized[0] - 1]
    const end = MONTH_LABELS[normalized[normalized.length - 1] - 1]
    return start === end ? start : `${start}-${end}`
  }

  return normalized.map((value) => MONTH_LABELS[value - 1]).join(', ')
}

/** The species' bloom months as they fall here: the enrichment's are the northern calendar's. */
const selectedBloomMonths = computed(() => {
  const months = selectedTree.value?.bloom_months
  return months ? localMonths(Array.from(months), cityLatitude.value) : null
})

/** The species' recorded shades as swatches: leaf, autumn leaf, bark. */
const speciesShades = computed(() => {
  const tree = selectedTree.value
  if (!tree) return []
  const list = (values: string[] | null | undefined) => Array.isArray(values) ? values : values ? Array.from(values as Iterable<string>) : []
  return [
    ...list(tree.foliage_colors).map((color) => ({ label: `Leaf ${color}`, color })),
    ...list(tree.fall_foliage_colors).map((color) => ({ label: `Autumn leaf ${color}`, color })),
    ...(tree.trunk_color ? [{ label: `Bark ${tree.trunk_color}`, color: tree.trunk_color }] : []),
  ]
})

function formatSunExposure(values: string[] | null) {
  if (!Array.isArray(values) || values.length === 0) return null
  return values
    .map((value) => formatTitleCase(value))
    .filter((value): value is string => Boolean(value))
    .join(', ')
}

function formatCrownWidth(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return null
  return `${value.toFixed(1)} m (${Math.round(value * 3.28084)} ft)`
}

/**
 * A measured height as measured; a predicted one rounded to the metre and
 * marked as an estimate. A measured height is the inventory's own where it
 * recorded one, else a LIDAR survey's; the row does not say which
 * (docs/TREE_HEIGHT.md).
 */
function formatTreeHeight(tree: Pick<PopupTreeRow, 'height_m' | 'predicted_height_m'>): { value: string; hint: string } | null {
  if (validTreeHeight(tree.height_m)) {
    return { value: `${tree.height_m.toFixed(1)} m (${Math.round(tree.height_m * 3.28084)} ft)`, hint: 'measured' }
  }
  if (validTreeHeight(tree.predicted_height_m)) {
    const metres = Math.round(tree.predicted_height_m)
    return { value: `~${metres} m (${Math.round(tree.predicted_height_m * 3.28084)} ft)`, hint: 'est. from trunk diameter' }
  }
  return null
}

function formatDbh(value: number | null) {
  if (value == null || !Number.isFinite(value)) return null
  return `${value.toFixed(2)}"`
}

async function showTreeCard(feature: GeoJSON.Feature, fallbackCoords: [number, number]) {
  if (!mapRef.value) return
  const requestToken = ++popupRequestToken
  const id = feature.properties?.id
  // A resident circle knows its row in its block, not its id.
  const rowid = feature.properties?.rowid
  const byRowid = typeof rowid === 'number' && Number.isInteger(rowid) && rowid >= 0
  if (!byRowid && (!id || id === 'unkwn')) return
  const featureCoords = feature.geometry?.type === 'Point'
    ? (feature.geometry.coordinates as [number, number])
    : fallbackCoords
  startTreeCardLoading(featureCoords)
  const safeId = String(id).replace(/'/g, "''")
  const cityBiome = getCityBiome(selectedCity.value).replace(/'/g, "''")
  const cityEcoregionId = getCityEcoregionId(selectedCity.value)
  // The fit is to the bookmark's ecoregion, so a tree in no city has none.
  // The read names the table of the cell the tree stands in (the worker
  // loads it if it has been dropped), not the union of every cell held.
  const cardQuery = (from: string) => `
      SELECT
        tf.tree_id,
        CAST(tf.city AS VARCHAR) AS city,
        CAST(tf.display_name AS VARCHAR) AS display_name,
        tf.notable,
        tf.species,
        tf.cultivar,
        tf.plant_date,
        tf.dbh,
        tf.crown_width_m,
        tf.height_m,
        tf.predicted_height_m,
        tf.predicted_crown_width_m,
        tf.tree_form,
        CASE
          WHEN CAST(tf.city AS VARCHAR) = '${NO_CITY}' THEN NULL
          WHEN se.native_ecoregions IS NULL OR len(se.native_ecoregions) = 0 THEN NULL
          WHEN list_contains(se.native_ecoregions, ${cityEcoregionId}) THEN 'Native here'
          WHEN EXISTS (
            SELECT 1
            FROM ecoregion_info ei
            WHERE list_contains(se.native_ecoregions, ei.ecoregion_id)
              AND ei.biome = '${cityBiome}'
          ) THEN 'Biome match'
          ELSE 'Different biome'
        END AS ecological_fit,
        se.is_evergreen,
        se.mature_height_min_ft,
        se.mature_height_max_ft,
        se.canopy_spread_min_ft,
        se.canopy_spread_max_ft,
        se.growth_rate,
        se.lifespan_min_years,
        se.lifespan_max_years,
        se.drought_tolerance,
        se.water_needs,
        se.sun_exposure,
        se.bloom_months,
        se.wildlife_value,
        se.fire_risk,
        tf.data_source,
        tf.submission_photo_url,
        se.description,
        se.photo_url,
        se.photo_license,
        se.photo_attribution,
        se.trunk_photo_url,
        se.trunk_photo_license,
        se.trunk_photo_attribution,
        se.foliage_colors,
        se.fall_foliage_colors,
        se.trunk_color
      FROM ${from} tf
      LEFT JOIN species_enrichment se ON tf.species = se.species
      WHERE ${byRowid ? `tf.rn = ${rowid}` : `tf.tree_id = '${safeId}'`}
      LIMIT 1
    `
  try {
    let { rows } = await duckQuery(cardQuery(TREES_AT_TOKEN), { at: { lng: featureCoords[0], lat: featureCoords[1] } })
    // A tile's point is quantised: a tree on a cell's edge can read as its neighbour's.
    if (!rows.length && !byRowid) ({ rows } = await duckQuery(cardQuery('trees_fast')))
    if (requestToken !== popupRequestToken) return
    const row = rows[0] as unknown as PopupTreeRow | undefined
    if (!row) {
      closeTreeCard()
      return
    }
    selectTree(row, featureCoords)
  } catch (e) {
    console.error('[Tree Card Query Error]', e)
    if (requestToken === popupRequestToken) closeTreeCard()
  }
}

// --- Tree interaction binding (one-time after layers are first added) ---

function bindTreeInteractions() {
  if (!mapRef.value || treeInteractionsBound) return
  // Per colour, so read at each event: a colour change rebuilds them.
  const interactiveLayers = () => mapRef.value ? treeCircleLayerIds(mapRef.value) : []
  const updateTreeCursor = (point?: maplibregl.PointLike) => {
    if (!mapRef.value) return
    if (!point) {
      mapRef.value.getCanvas().style.cursor = ''
      return
    }
    const screenPoint = maplibregl.Point.convert(point)
    const overTree = treesResident()
      ? !!pickResidentTree(screenPoint)
      : mapRef.value.queryRenderedFeatures(point, { layers: interactiveLayers() }).length > 0
    mapRef.value.getCanvas().style.cursor = overTree || pickCrownSprite(screenPoint) ? 'pointer' : ''
  }

  mapRef.value.on('click', (e) => {
    if (!mapRef.value) return
    const crown = pickCrownSprite(e.point)
    const picked = crown || treesResident() ? undefined : pickTappedTree(e.point, interactiveLayers())
    if (props.simplified) showMapTapRing(e.point, !!crown || (!!picked && isSelectableTree(picked)))
    if (crown) {
      void showTreeCard({ type: 'Feature', geometry: { type: 'Point', coordinates: [crown.lng, crown.lat] }, properties: { id: crown.id } }, [crown.lng, crown.lat])
      return
    }
    if (treesResident()) {
      const dot = pickResidentTree(e.point)
      if (dot) void showTreeCard({ type: 'Feature', geometry: { type: 'Point', coordinates: [dot.lng, dot.lat] }, properties: { rowid: dot.rowid } }, [dot.lng, dot.lat])
      return
    }
    if (!picked) return
    void showTreeCard(picked as unknown as GeoJSON.Feature, [e.lngLat.lng, e.lngLat.lat])
  })
  mapRef.value.on('mousemove', (e) => { updateTreeCursor(e.point) })
  mapRef.value.on('mouseout', () => { updateTreeCursor() })
  treeInteractionsBound = true
}

// --- Landmark interactions (bound once after layer exists) ---

function bindLandmarkInteractions() {
  if (!mapRef.value || landmarkInteractionsBound) return
  landmarkInteractionsBound = true

  mapRef.value.on('mouseenter', 'landmarks-eye', (e) => {
    if (!mapRef.value) return
    mapRef.value.getCanvas().style.cursor = 'pointer'
    const feature = e.features?.[0]
    if (!feature) return
    const name = feature.properties?.name as string | undefined
    if (!name) return
    const coords = (feature.geometry as GeoJSON.Point).coordinates as [number, number]
    if (activeLandmarkPopup) { activeLandmarkPopup.remove(); activeLandmarkPopup = null }
    activeLandmarkPopup = new maplibregl.Popup({
      closeButton: false,
      closeOnClick: false,
      className: 'landmark-popup',
      offset: 14,
    })
      .setLngLat(coords)
      .setHTML(`<strong>${name}</strong>`)
      .addTo(mapRef.value)
  })

  mapRef.value.on('mouseleave', 'landmarks-eye', () => {
    if (!mapRef.value) return
    mapRef.value.getCanvas().style.cursor = ''
    activeLandmarkPopup?.remove()
    activeLandmarkPopup = null
  })

  mapRef.value.on('click', 'landmarks-eye', (e) => {
    if (!mapRef.value) return
    const feature = e.features?.[0]
    if (!feature) return
    const coords = (feature.geometry as GeoJSON.Point).coordinates as [number, number]
    mapRef.value.flyTo({ center: coords, zoom: 16, pitch: 50, duration: 2000, essential: true })
  })
}

// --- WASD keyboard pan (smooth acceleration) ---

const wasdHeld = new Set<string>()
const wasdVelocity = { x: 0, y: 0 }
let wasdRafId: number | null = null

function wasdTick() {
  let dx = 0, dy = 0
  for (const key of wasdHeld) {
    const dir = WASD_DIRS[key]
    if (dir) { dx += dir[0]; dy += dir[1] }
  }
  if (dx !== 0 && dy !== 0) {
    const len = Math.sqrt(dx * dx + dy * dy)
    dx /= len; dy /= len
  }
  if (dx !== 0 || dy !== 0) {
    wasdVelocity.x += dx * WASD_ACCEL
    wasdVelocity.y += dy * WASD_ACCEL
    const speed = Math.sqrt(wasdVelocity.x ** 2 + wasdVelocity.y ** 2)
    if (speed > WASD_MAX_SPEED) {
      wasdVelocity.x = (wasdVelocity.x / speed) * WASD_MAX_SPEED
      wasdVelocity.y = (wasdVelocity.y / speed) * WASD_MAX_SPEED
    }
  } else {
    wasdVelocity.x *= WASD_FRICTION
    wasdVelocity.y *= WASD_FRICTION
  }
  if (Math.abs(wasdVelocity.x) > 0.1 || Math.abs(wasdVelocity.y) > 0.1) {
    mapRef.value?.panBy([wasdVelocity.x, wasdVelocity.y], { duration: 0 })
    wasdRafId = requestAnimationFrame(wasdTick)
  } else {
    wasdVelocity.x = 0
    wasdVelocity.y = 0
    wasdRafId = null
  }
}

function onWasdKeyDown(e: KeyboardEvent) {
  if (!mapRef.value) return
  const tag = (e.target as HTMLElement)?.tagName?.toLowerCase()
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button' || (e.target as HTMLElement)?.isContentEditable) return
  const key = e.key.toLowerCase()
  if (!WASD_DIRS[key]) return
  e.preventDefault()
  wasdHeld.add(key)
  if (wasdRafId === null) wasdRafId = requestAnimationFrame(wasdTick)
}

function onWasdKeyUp(e: KeyboardEvent) {
  wasdHeld.delete(e.key.toLowerCase())
}

// --- Cache purge ---

const cacheRefreshing = ref(false)

async function purgeAndRefresh() {
  if (cacheRefreshing.value) return
  cacheRefreshing.value = true
  startTileRefreshMessage()
  try {
    await invalidateTileCaches()
    forceTreesTileRefetchPass()
  } finally {
    cacheRefreshing.value = false
    stopTileRefreshMessage()
  }
}

// --- City switching ---

async function switchCity(city: CityCode, landingCoords?: [number, number], animate = true) {
  if (city === lifecycleRequestedCity.value && city === lifecycleRenderedCity.value) return
  closeTreeCard()
  const transition = lifecycleStartCitySwitch(city)

  try {
    const { center, name } = CITY_CONFIG[city]
    mapRef.value?.stop()

    if (!animate) {
      mapRef.value?.jumpTo({ center: landingCoords ?? center, zoom: 13.5, bearing: INTRO_END_BEARING })
    } else if (props.simplified) {
      // On mobile, use a smooth but shorter animation than the globe swoop.
      // A windowed map lifts its floor for the flight (flyTo arcs out between
      // cities) and fetches no tiles until it lands: the old city's window
      // has nothing to draw along the way.
      if (mapWindow) {
        windowFlight = true
        mapRef.value?.setMinZoom(0)
        setAutoTileFetchEnabled(false)
      }
      try {
        await new Promise<void>((resolve) => {
          if (!mapRef.value) return resolve()
          mapRef.value.flyTo({
            center: landingCoords ?? center,
            zoom: 13.5,
            bearing: INTRO_END_BEARING,
            duration: 5000,
            essential: true,
          })
          const onEnd = () => { mapRef.value?.off('moveend', onEnd); resolve() }
          mapRef.value.once('moveend', onEnd)
        })
      } finally {
        if (mapWindow) {
          windowFlight = false
          mapRef.value?.setMinZoom(mapWindow.policy.floorZoom)
          setAutoTileFetchEnabled(true)
          void followWindowFloor()
        }
      }
    } else {
      await runGlobeSwoopTo(center, name, landingCoords)
    }

    if (!lifecycleMatches(transition)) return

    // Put the new bookmark in context before accepting the transition so stale
    // switch completions cannot overwrite the lifecycle's current request.
    markWindowLoadStarted()
    await setCityContext(city)
    if (!lifecycleCommitContextCity(transition)) return
    if (readRouteCity(route.query.city) !== city) {
      void router.replace({ query: { ...route.query, city } })
    }
  } catch (e) {
    if (!lifecycleMatches(transition)) return
    console.error('[CitySwitch] failed', e)
    // On failure, transition back to ready so the UI isn't stuck
    lifecycleForceReady(transition)
    return
  }
  // NOTE: we don't transition to ready here — the sourcedata handler does
  // that when tiles actually render (via lifecycleTilesLoaded / lifecycleCitySwitchReady).
}

// --- The bookmark follows the camera ---
//
// The trees on screen are whatever is under the camera, so a pan or a flight
// from one inventory into the next needs no city switch. What a city still
// scopes is everything said about it: the URL, the selector, the landmarks,
// the chat and the dashboards. When the camera settles over another city's
// trees that city becomes the bookmark, quietly.

/** Below this the camera is passing over a region, not looking at a place. */
const BOOKMARK_MIN_ZOOM = 10
type WorldIndex = { directory: WorldDirectory; index: Map<number, number> }
let worldDirectoryIndex: WorldIndex | null = null
/** A block's row count by its z12 tile, from the world directory (followWindowFloor). */
let blockRows: { world: WorldIndex; rowsAt: (bx: number, by: number) => number } | null = null
let bookmarkFollowing = false

async function worldIndex() {
  if (!worldDirectoryIndex) {
    const directory = await getWorldDirectory()
    if (directory) worldDirectoryIndex = { directory, index: directoryIndex(directory) }
  }
  return worldDirectoryIndex
}

/** The city whose trees the map's centre is over, if the camera is close enough to be looking at one. */
function bookmarkUnderCamera(world: NonNullable<typeof worldDirectoryIndex>): CityCode | null {
  const map = mapRef.value
  if (!map || map.getZoom() < BOOKMARK_MIN_ZOOM) return null
  const centre = map.getCenter()
  const city = bookmarkAt(world.directory, world.index, centre.lng, centre.lat)
  return city && city in CITY_CONFIG ? city : null
}

/**
 * A phone's zoom-out floor follows the ground under the camera
 * (cityWindow.ts windowFloorAt): out to z11 where the trees a view could pull
 * in fit the budget, the tier's floor over dense ground. The worker's tile
 * gate asks the same function of the same block counts. A camera left below
 * the floor of the ground it has panned onto eases in to it; that ease's own
 * moveend then sets the floor.
 */
async function followWindowFloor() {
  const map = mapRef.value
  if (!mapWindow || !map || windowFlight || disposed) return
  const world = await worldIndex().catch(() => null)
  if (!world || mapRef.value !== map || windowFlight || disposed) return
  let rows = blockRows
  if (!rows || rows.world !== world) {
    const { directory, index } = world
    rows = { world, rowsAt: (bx, by) => { const i = index.get(blockKey(bx, by)); return i === undefined ? 0 : directory.blocks[i + 1] } }
    blockRows = rows
  }
  const { lng, lat } = map.getCenter()
  const floor = windowFloorAt(mapWindow.policy, rows.rowsAt, lng, lat)
  if (floor === map.getMinZoom()) return
  if (map.getZoom() < floor - 0.001) {
    map.easeTo({ zoom: floor, duration: 400 })
    return
  }
  map.setMinZoom(floor)
}

async function followBookmark() {
  // Not mid-load, mid-intro or mid-flight to a city someone picked; not while a
  // chat answer about this city is painted on the map (a standing rule is about
  // every city, and follows); not in the nearby picker.
  if (bookmarkFollowing || disposed || !mapActive || !mapRef.value) return
  if (lifecyclePhase.value !== 'ready' || introActive.value || props.nearbyLocation) return
  if (publishedTreeIdFilterSql.value || colorOverrideSql.value) return
  bookmarkFollowing = true
  try {
    const world = await worldIndex()
    if (!world) return
    const city = bookmarkUnderCamera(world)
    if (!city || city === selectedCity.value || lifecyclePhase.value !== 'ready') return
    const transition = lifecycleRequestCity(city)
    await setCityContext(city)
    // A city picked meanwhile, or a camera that has moved on, wins.
    if (!lifecycleMatches(transition) || lifecyclePhase.value !== 'ready' || bookmarkUnderCamera(world) !== city) {
      if (lifecycleMatches(transition)) lifecycleRequestCity(selectedCity.value)
      return
    }
    lifecycleAdoptCity(city)
    commitResolvedCity(city)
    mapContainer.value?.setAttribute('data-trees-loaded-for', city)
    console.info('[Map] bookmark follows the camera', { city })
    if (readRouteCity(route.query.city) !== city) void router.replace({ query: { ...route.query, city } })
  } catch (e) {
    console.warn('[Map] bookmark follow failed', e)
  } finally {
    bookmarkFollowing = false
  }
}

/**
 * Zoomed out past COUNTRY_ZOOM the camera is looking at a country: the one
 * whose nearest city is under the centre becomes the active scope, and the
 * selector, the summary link and the summary page name it instead of the
 * bookmark city. Not on a phone's simplified map, whose floor keeps it near a city.
 */
let countryFlight: string | null = null
function followCountry() {
  const map = mapRef.value
  if (!map || !mapActive || disposed) return
  // The flight to a picked country lands in that country, whichever city is
  // nearest the middle of its box.
  if (countryFlight && map.getZoom() < COUNTRY_ZOOM) {
    setActiveCountry(countryFlight)
    countryFlight = null
    return
  }
  countryFlight = null
  if (map.getZoom() >= COUNTRY_ZOOM) {
    setActiveCountry(null)
    return
  }
  const { lat, lng } = map.getCenter()
  setActiveCountry(countryAt(lat, lng))
}

/** Fly out to a country picked in the selector, flat and north up, once the map is on screen. */
function flyToPendingCountry(): boolean {
  const map = mapRef.value
  const country = pendingCountryView.value
  if (!map || !country || !mapActive || disposed) return false
  pendingCountryView.value = null
  const view = countryView(country)
  if (!view) return false
  if (pendingSwoopFlyTimeout != null) {
    window.clearTimeout(pendingSwoopFlyTimeout)
    pendingSwoopFlyTimeout = null
  }
  map.stop()
  countryFlight = country
  map.flyTo({ center: [view.lng, view.lat], zoom: view.zoom, pitch: 0, bearing: 0, duration: 2400, essential: true })
  return true
}

watch(pendingCountryView, () => { flyToPendingCountry() })

// A move that ended while the map was not ready (mid-intro, mid-load) gets its bookmark once it is.
watch([lifecyclePhase, introActive], () => { void followBookmark() })

// React to URL city changes driven by the sidebar CitySelector.
// During initialization there is no meaningful in-flight city to preserve, so
// update selectedCity immediately. Once the map is live, newer requests should
// preempt older ones rather than wait behind them.
watch(
  () => route.query.city,
  (newCity) => {
    const city = Array.isArray(newCity) ? newCity[0] : newCity
    if (typeof city !== 'string' || !(city in CITY_CONFIG)) return
    // Kept alive behind another tab: onActivated catches the map up on return.
    if (!mapActive) return
    if (city === lifecycleRequestedCity.value && city === selectedCity.value) return
    // A switch to this city is already mid-flight (its swoop hasn't committed the
    // context yet) — a link that echoes the destination city must not restart it.
    if (city === lifecycleRequestedCity.value && lifecyclePhase.value === 'switching') return
    lifecycleRequestCity(city)
    if (lifecyclePhase.value === 'initializing' || lifecyclePhase.value === 'loading') {
      jumpMapToCity(city as CityCode)
      return
    }
    void switchCity(city as CityCode)
  },
)

// --- Geolocation ---

async function restoreGrantedUserLocation(applyCity: boolean): Promise<void> {
  if (typeof navigator === 'undefined' || !navigator.geolocation) return
  try {
    const permissionState = await getGeolocationPermissionState()
    if (permissionState !== 'granted') return
    if (!releaseSharedPositionWatch) {
      releaseSharedPositionWatch = acquireSharedPositionWatch()
    }
    const location = await refreshSharedPosition()
    setUserLocation(location.lat, location.lng, location.accuracy)
    if (applyCity) {
      silentlyApplyCity(location.lat, location.lng)
    }
  } catch {
    // best-effort, ignore errors
  }
}

/**
 * Update the city based on coordinates without triggering an animated camera transition.
 * Used for IP detection and background geolocation restores.
 */
function silentlyApplyCity(lat: number, lng: number): void {
  // A manual selection made while detection was in flight settles the city —
  // geolocation must not override it.
  if (initialUserCityDetectionDone.value) return
  const city = closestCityTo(lat, lng)
  if (city !== lifecycleRequestedCity.value) {
    lifecycleRequestCity(city)
    void router.replace({ query: { ...route.query, city } })
  }
}

/**
 * Set the user location pin and navigate: switches city with the globe swoop if the
 * closest city differs from the current one, otherwise pans to the coordinates.
 * This is the single authoritative path for GPS-driven navigation.
 */
function navigateToLocation(lat: number, lng: number): void {
  if (isInitialLoading.value || !mapRef.value) {
    deferNavigationUntilReady(lat, lng)
    return
  }
  const city = closestCityTo(lat, lng)
  if (city !== selectedCity.value) {
    void switchCity(city, [lng, lat])
  } else {
    flyTo({ lat, lng, zoom: props.simplified ? 18 : 15 })
  }
}

// "Find Me" is live from first paint, before the map has a city loaded. A
// press then does what a city pick from the (also never-disabled) selector
// does: it settles the initial city, so IP/geolocation bootstrap yields to it,
// and requests the user's city through the route. The camera move waits for
// the lifecycle to reach 'ready' -- flying mid-load would fight the city load
// and, on desktop, the intro animation.
let pendingLocateTarget: { lat: number; lng: number } | null = null

function deferNavigationUntilReady(lat: number, lng: number): void {
  pendingLocateTarget = { lat, lng }
  markInitialUserCityDetectionDone()
  const city = closestCityTo(lat, lng)
  if (readRouteCity(route.query.city) !== city) {
    void router.replace({ query: { ...route.query, city } })
  }
}

watch(isInitialLoading, (loading) => {
  if (loading || !pendingLocateTarget || !mapRef.value) return
  const { lat, lng } = pendingLocateTarget
  pendingLocateTarget = null
  navigateToLocation(lat, lng)
})

let userLocationMarker: maplibregl.Marker | null = null

watch([userLocation, mapRef], ([loc, map]) => {
  if (!map) return
  if (!loc) {
    userLocationMarker?.remove()
    userLocationMarker = null
    return
  }
  if (!userLocationMarker) {
    const el = document.createElement('div')
    el.className = 'user-location-marker'
    userLocationMarker = new maplibregl.Marker({ element: el })
  }
  userLocationMarker.setLngLat([loc.lng, loc.lat]).addTo(map)
}, { immediate: true })

function toggleUserLocation() {
  if (!navigator.geolocation) return
  if (!releaseSharedPositionWatch) {
    releaseSharedPositionWatch = acquireSharedPositionWatch()
  }
  if (userLocation.value) {
    // Already have a location — re-navigate so a city change is detected if needed.
    navigateToLocation(userLocation.value.lat, userLocation.value.lng)
    return
  }
  refreshSharedPosition()
    .then((location) => navigateToLocation(location.lat, location.lng))
    .catch((err) => { console.warn('[Geolocation]', (err as Error).message) })
}

// --- Camera fly-to ---

function bearingTo(from: [number, number], to: [number, number]): number {
  const toRad = (d: number) => (d * Math.PI) / 180
  const toDeg = (r: number) => (r * 180) / Math.PI
  const dLon = toRad(to[0] - from[0])
  const lat1 = toRad(from[1])
  const lat2 = toRad(to[1])
  const y = Math.sin(dLon) * Math.cos(lat2)
  const x = Math.cos(lat1) * Math.sin(lat2) - Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon)
  return (toDeg(Math.atan2(y, x)) + 360) % 360
}

/**
 * Rotate the camera to face `bearing`, pivoting around the ground point the
 * camera is currently centred on so the view swings in place rather than
 * translating. Driven by the compass overlay's cardinal buttons.
 */
function swoopToBearing(bearing: number) {
  if (!mapRef.value) return
  if (pendingSwoopFlyTimeout != null) {
    window.clearTimeout(pendingSwoopFlyTimeout)
    pendingSwoopFlyTimeout = null
  }
  mapRef.value.stop()
  mapRef.value.easeTo({
    bearing,
    around: mapRef.value.getCenter(),
    duration: COMPASS_SWOOP_MS,
    easing: (x) => x * (2 - x),
    essential: true,
  })
}

// Swoop camera to landmark — pivot to face the target first, then fly
watch(flyToTarget, (t) => {
  if (!mapRef.value || !t) return
  if (pendingSwoopFlyTimeout != null) {
    window.clearTimeout(pendingSwoopFlyTimeout)
    pendingSwoopFlyTimeout = null
  }
  mapRef.value.stop()
  if (props.simplified) {
    mapRef.value.flyTo({ center: [t.lng, t.lat], zoom: t.zoom ?? 16, pitch: 0, duration: 1500, essential: true })
    return
  }
  const center = mapRef.value.getCenter()
  const targetBearing = bearingTo([center.lng, center.lat], [t.lng, t.lat])
  mapRef.value.easeTo({ bearing: targetBearing, duration: 3000, easing: (x) => x * (2 - x) })
  pendingSwoopFlyTimeout = window.setTimeout(() => {
    mapRef.value!.flyTo({ center: [t.lng, t.lat], zoom: t.zoom ?? 16, pitch: 60, bearing: targetBearing, duration: 3200, essential: true })
    pendingSwoopFlyTimeout = null
  }, 2200)
})

// --- Watchers ---

// Reload tiles when query, filter, or revision changes
watch([effectiveMapQuery, publishedTreeIdFilterSql, mapQueryRevision, dbhColors, colorOverrideSql, publishedTreeRule, speciesShadeQuery, foliageDay], async () => {
  if (!mapRef.value) return
  // The bookmark moved and nothing the map draws did (the trees follow the
  // camera): no refetch, no message, and the trees on screen stay as they are.
  if (lifecyclePhase.value === 'ready' && configuredSignature !== null && mapConfigSignature() === configuredSignature) return
  // City loads have their own overlay; route and chat changes refresh in place.
  // The resident desktop layer keeps drawing the old set (or the old colours)
  // until the new one is ready, so it says so only if that takes a while.
  let refreshMessageTimer: ReturnType<typeof setTimeout> | null = null
  if (lifecyclePhase.value === 'ready') {
    if (treesResident()) refreshMessageTimer = setTimeout(startTileRefreshMessage, 400)
    else startTileRefreshMessage()
  } else {
    loadingMessage.value = 'Counting our conifers...'
  }
  const stopRefreshMessage = () => {
    if (refreshMessageTimer) clearTimeout(refreshMessageTimer)
    stopTileRefreshMessage()
  }
  lastVisibleRangeSigByZoom.clear()
  introLockedRangeByZoom.clear()
  try {
    if (!await configureMapQuery()) {
      if (refreshMessageTimer) clearTimeout(refreshMessageTimer)
      return
    }
  } catch (error) {
    mapError.value = (error as Error).message
    stopRefreshMessage()
    return
  }
  // Re-arm the "trees source loaded" one-shot only once the worker is actually
  // configured for the new query and the refetch is about to be issued. Arming it
  // before the awaits let tiles still in flight from the PREVIOUS query satisfy it —
  // on a city switch that meant the lifecycle reached 'ready' (overlay hidden, chat
  // unlocked) on an empty tile pass built from the old city's data.
  mapQueryChangedAt = nowMs()
  firstTreesSourceLoadedLogged = false
  firstMapIdleAfterPublishLogged = false
  // Use forceTreesTileRefetchPass instead of addTreeLayers so the tile URL nonce is always
  // incremented after a publish. setTiles/reload alone can leave MapLibre's internal tile
  // cache serving stale data (old filtered trees popping in); a new nonce forces a clean fetch.
  const refreshed = forceTreesTileRefetchPass()
  applyColorToLayers()
  if (treesResident()) {
    // A recolour fires no "first loaded" event; the sync settling is the end of it.
    try {
      await refreshed
    } catch (error) {
      console.warn('[Map] resident trees refresh failed', error)
    }
    if (refreshMessageTimer) clearTimeout(refreshMessageTimer)
    if (lifecyclePhase.value === 'ready') stopTileRefreshMessage()
  }
})

// When the worker posts new color info (init or agent override), rebuild layers
watch(workerDistinctColors, () => {
  // Not map.loaded(): that waits for every tile too, and a colour with no
  // layer of its own is not drawn at all (each colour is its own source layer).
  if (!mapRef.value?.isStyleLoaded()) return
  applyColorToLayers()
})

// Update the landmark GeoJSON source (or add the layer for the first time) when landmark data loads.
watch(landmarks, (lms) => {
  if (!mapRef.value?.loaded()) return
  if (!mapRef.value.hasImage('landmark-eye')) registerLandmarkEyeIcon(mapRef.value)
  addLandmarkLayer(mapRef.value, lms)
  if (!landmarkInteractionsBound) bindLandmarkInteractions()
})

// Keep city marker highlight in sync with selected city
watch(selectedCity, (city) => {
  if (!mapRef.value?.loaded()) return
  updateCityMarkersSelected(mapRef.value, city)
})

async function initializeRequestedCity(map: maplibregl.Map): Promise<void> {
  while (!disposed) {
    const city = (lifecycleRequestedCity.value ?? selectedCity.value) as CityCode
    const transition = lifecycleStartLoading(lifecycleCurrentSnapshot(city) ?? undefined)
    if (!transition) return

    loadingMessage.value = 'Counting our conifers...'
    mapQueryChangedAt = nowMs()
    firstTreesSourceLoadedLogged = false
    firstMapIdleAfterPublishLogged = false
    lastVisibleRangeSigByZoom.clear()
    introLockedRangeByZoom.clear()
    jumpMapToCity(city)

    markWindowLoadStarted()
    await setCityContext(city)
    if (disposed) return
    if (!lifecycleCommitContextCity(transition)) continue
    await placeCameraOnInstantDeepLink(city)
    if (disposed) return
    if (!lifecycleMatches(transition)) continue
    if (!await configureMapQuery()) continue
    if (disposed) return
    if (!lifecycleMatches(transition)) continue

    addTreeLayers()
    bindTreeInteractions()

    // Both layouts: below TREES_SOURCE_MINZOOM the tree tiles cut out, and the
    // city markers are the only thing left to render — without them the mobile
    // map went completely blank when zoomed out past the heatmap.
    addCityMarkers(map, city)
    if (!globeMarkersBound) {
      globeMarkersBound = true
      bindCityMarkerInteractions(map, (code) => { void switchCity(code) })
    }

    if (landmarks.value.length > 0) {
      registerLandmarkEyeIcon(map)
      addLandmarkLayer(map, landmarks.value)
      bindLandmarkInteractions()
    }

    return
  }
}

// --- Lifecycle ---

onMounted(async () => {
  window.addEventListener('keydown', onWasdKeyDown)
  window.addEventListener('keyup', onWasdKeyUp)
  // Resolve the initial city before hydrating any map or query state.
  await router.isReady()
  if (disposed) return
  const mountedRouteCity = readRouteCity(route.query.city)
  if (!initialUserCityDetectionDone.value) {
    const bootstrapResolution = await resolveBootstrapCity({
      routeCity: mountedRouteCity,
      defaultCity: selectedCity.value as CityCode,
      resolveSharedLocationCity: async () => {
        await restoreGrantedUserLocation(true)
        return lifecycleRequestedCity.value as CityCode | null
      },
    })
    if (disposed) return
    if (initialUserCityDetectionDone.value) {
      // The user picked a city from the (never-disabled) selector while
      // detection was in flight — their choice wins over the detected city.
      commitResolvedCity((lifecycleRequestedCity.value ?? selectedCity.value) as CityCode)
    } else {
      commitResolvedCity(bootstrapResolution.city)
      if (bootstrapResolution.source !== 'route' && readRouteCity(route.query.city) !== bootstrapResolution.city) {
        await router.replace({ query: { ...route.query, city: bootstrapResolution.city } })
      }
      markInitialUserCityDetectionDone()
    }
  } else {
    const resolvedBootstrapCity = (lifecycleRequestedCity.value ?? mountedRouteCity ?? selectedCity.value) as CityCode
    commitResolvedCity(resolvedBootstrapCity)
  }
  if (disposed) return
  if (!props.nearbyLocation) void restoreGrantedUserLocation(false)

  // Kick off DuckDB init now that the city is known so it runs in parallel with
  // map style loading instead of waiting until the map's 'load' event fires.
  preWarmForCity(mapDisplayCity.value)

  if (!isWebGLSupported()) {
    mapError.value = 'Your browser does not support WebGL, which is required to display the map. Try enabling hardware acceleration in your browser settings, or use a different browser.'
    lifecycleForceReady() // Force to ready so error message is visible
    return
  }

  mapInitStartedAt = nowMs()
  console.info('[Perf] map:init:start')

  const map = new maplibregl.Map({
    container: mapContainer.value!,
    style: basemapStyleUrl(resolvedTheme.value),
    zoom: props.nearbyLocation ? 17 : props.simplified ? 13 : INTRO_START_ZOOM,
    center: props.nearbyLocation ? [props.nearbyLocation.lng, props.nearbyLocation.lat] : CITY_CONFIG[mapDisplayCity.value].center,
    pitch: props.simplified ? 0 : 60,
    bearing: props.simplified ? INTRO_END_BEARING : INTRO_START_BEARING,
    maxPitch: props.simplified ? 0 : 70,
    maxZoom: 21,
    minZoom: mapWindow?.policy.floorZoom,
    keyboard: true,
  })
  mapRef.value = map
  if (mapWindow) {
    lockWindowRotation(map)
    // The first pinch against the floor says why the map stops there.
    map.on('zoomend', (e) => {
      if (floorHintShown || !(e as { originalEvent?: unknown }).originalEvent) return
      if (map.getZoom() > map.getMinZoom() + 0.05) return
      floorHintShown = true
      floorHintVisible.value = true
      floorHintTimer = setTimeout(() => { floorHintVisible.value = false }, 4000)
    })
  }
  releaseMapTheme = bindMapTheme(map)
  mapResizeObserver = new ResizeObserver(() => map.resize())
  mapResizeObserver.observe(mapContainer.value!)
  // Debug / e2e handle. Playwright needs the live map to hit-test a rendered
  // tree and click its exact pixel — see e2e/tree-card.spec.ts.
  ;(window as unknown as { __treeMap?: maplibregl.Map }).__treeMap = map
  // Seed the compass before the first 'move' so it doesn't briefly read north
  // while the camera actually starts at INTRO_START_BEARING.
  mapBearing.value = map.getBearing()

  if (!props.simplified) setMapInteractions(false)

  const updateScrollZoomSpeed = () => {
    // Faster traversal at city/region scale, tapering smoothly to precise
    // street-level navigation. Extra acceleration for continent/world views.
    const t = Math.max(0, Math.min(1, (14 - map.getZoom()) / 3))
    const far = Math.max(0, Math.min(1, (11 - map.getZoom()) / 6))
    const multiplier = 1.3 * (1 + 2 * t * t * (3 - 2 * t) + 2 * far * far * (3 - 2 * far))
    map.scrollZoom.setWheelZoomRate(SCROLL_WHEEL_ZOOM_RATE * multiplier)
    map.scrollZoom.setZoomRate(SCROLL_ZOOM_RATE * multiplier)
  }
  updateScrollZoomSpeed()
  map.on('zoom', updateScrollZoomSpeed)

  map.on('error', (e) => {
    const err = (e as any).error
    if (err?.type === 'webglcontextcreationerror') {
      mapError.value = 'Failed to initialize the map renderer (WebGL error). Try enabling hardware acceleration in your browser settings.'
      lifecycleForceReady() // Force to ready so error message is visible
    }
  })

  // The MapCompass overlay replaces the built-in compass button on both layouts.
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
  ensureZoomControlLabel()
  // MapLibre emits move for zoom, rotation and panning. Subscribing to zoom
  // as well doubles bounds calculations and worker RPCs during wheel zoom.
  map.on('move', updateZoomLevel)

  map.on('load', () => {
    console.info('[Perf] map:style:load', { ms: Math.round(nowMs() - mapInitStartedAt) })
    updateZoomLevel()

    map.on('sourcedata', (e) => {
      if (!mapQueryChangedAt) return
      if (e.sourceId === 'trees') {
        logIconLayerDebug('trees-sourcedata', {
          isSourceLoaded: e.isSourceLoaded,
          sourceDataType: (e as any).sourceDataType,
          coord: (e as any).coord,
          tile: (e as any).tile,
        })
      }
      if (e.sourceId === 'trees' && e.isSourceLoaded) onTreesFirstLoaded()
      if (e.sourceId === 'carto-dark' && e.isSourceLoaded) {
        console.info('[Perf] map:basemap-source:loaded', { msSinceMapInit: Math.round(nowMs() - mapInitStartedAt) })
      }
    })

    map.on('moveend', () => { logIconLayerSnapshot('moveend'); followCountry(); void followBookmark(); void followWindowFloor() })

    map.on('idle', () => {
      if (hasUrlFilters.value && treesResident()) {
        // Under a filter the count is the matching trees held: only a settled view can say there are none.
        nearbyEmpty.value = residentViewSettled() && residentTreeCount() === 0
      } else if ((props.nearbyLocation || hasUrlFilters.value) && map.getSource('trees') && map.isSourceLoaded('trees')) {
        const layers = [...treeCircleLayerIds(map), ...treeHeatLayerIds(map)]
        // The desktop's close-up renderer is a custom layer, so rendered circle
        // features disappear there even while matching trees are on screen.
        nearbyEmpty.value = hasUrlFilters.value
          ? treeSourceFeatureCount(map) === 0
          : layers.length > 0 && map.queryRenderedFeatures(undefined, { layers }).length === 0
      } else {
        nearbyEmpty.value = false
      }
      if (!mapQueryChangedAt || firstMapIdleAfterPublishLogged) return
      firstMapIdleAfterPublishLogged = true
      console.info('[Perf] map:first-idle-after-publish', { msSincePublish: Math.round(nowMs() - mapQueryChangedAt) })
      logIconLayerSnapshot('first-idle-after-publish')
    })

    void ensureTileProtocolRegistered((lifecycleRequestedCity.value ?? selectedCity.value) as CityCode)
      .then(async () => {
        if (disposed) return
        await initializeRequestedCity(map)
      })
      .catch((e) => {
        if (disposed) return
        mapError.value = (e as Error).message
        lifecycleForceReady(lifecycleRenderedCity.value ? { id: 0, city: lifecycleRenderedCity.value } : null) // Force to ready so error is visible
      })
  })
})

/**
 * The first draw of the trees after a city load or a query change: the tile
 * source's first loaded event on a phone, the resident layer's first set on
 * the desktop. Moves the lifecycle on and starts the intro and the prewarm.
 */
function onTreesFirstLoaded() {
  if (!mapQueryChangedAt || firstTreesSourceLoadedLogged) return
  firstTreesSourceLoadedLogged = true
  const loadedCity = (lifecycleRequestedCity.value ?? selectedCity.value) as CityCode
  const transition = lifecycleCurrentSnapshot(loadedCity)
  if (!transition) return
  // Notify the lifecycle state machine that the trees are drawn.
  // On initial load: loading → intro (desktop) or loading → ready (mobile).
  // On city switch: switching → ready.
  if (lifecyclePhase.value === 'switching') {
    lifecycleCitySwitchReady(transition)
  } else {
    lifecycleTilesLoaded(transition, !!props.simplified)
  }
  mapContainer.value?.setAttribute('data-trees-loaded-for', loadedCity)
  performance.mark(`trees:${loadMode}:ready`)
  performance.measure(`trees:${loadMode}:load`, `trees:${loadMode}:start`, `trees:${loadMode}:ready`)
  stopTileRefreshMessage()
  console.info('[Perf] map:trees-source:loaded', {
    msSincePublish: Math.round(nowMs() - mapQueryChangedAt),
    resident: treesResident(),
  })
  // The LOD prewarm batches the tiles around the camera at three zooms. A
  // phone's own view asks for what it shows, and nearby mode opens on one
  // street. On the desktop it waits for the intro to land:
  // the worker has one connection, and a prewarm beside the fly-out held
  // the camera at the start pose for over a minute on Boston. A city
  // switch has no intro, so runIntroZoomOut resolves at once. A page
  // opened on a tree lands there instead of flying out. A desktop drawing
  // its trees from memory has no tiles to warm.
  const intro = props.simplified ? Promise.resolve()
    : pendingInstantDeepLink ? landOnDeepLink() : runIntroZoomOut()
  if (!props.nearbyLocation && !props.simplified && !treesResident()) {
    void intro.then(() => {
      // A city switch that cancelled the intro starts its own prewarm.
      if (disposed || lifecyclePhase.value !== 'ready' || prewarmStartedForRevision === mapQueryRevision.value) return
      prewarmStartedForRevision = mapQueryRevision.value
      return prewarmLodCaches()
    }).catch((err) => { console.warn('[Perf] map:prewarm:failed', err) })
  }
}

// App.vue keeps MapView alive across tabs, so the MapLibre instance, its tiles
// and the loaded city survive a visit to Summary or Species. Those tabs can
// change the city (CitySelector/activateCity) while the map is hidden; on return
// jump straight to it rather than replaying the globe swoop.
let firstActivation = true

onActivated(() => {
  mapShown.value = true
  if (firstActivation) { firstActivation = false; return }
  mapActive = true
  window.addEventListener('keydown', onWasdKeyDown)
  window.addEventListener('keyup', onWasdKeyUp)
  const map = mapRef.value
  if (!map) return
  map.resize()
  // The summary tab may have picked a country: fly out to it. Otherwise the
  // camera decides the scope again here.
  if (!flyToPendingCountry()) followCountry()
  const city = readRouteCity(route.query.city) ?? (lifecycleRequestedCity.value ?? selectedCity.value) as CityCode
  // Before the first city has rendered, initializeRequestedCity's loop is still
  // running and follows lifecycleRequestedCity itself.
  if (lifecycleRenderedCity.value === null) return
  if (city !== lifecycleRenderedCity.value || lifecyclePhase.value === 'loading') {
    void switchCity(city, undefined, false)
  }
})

onDeactivated(() => {
  mapShown.value = false
  mapActive = false
  window.removeEventListener('keydown', onWasdKeyDown)
  window.removeEventListener('keyup', onWasdKeyUp)
  wasdHeld.clear()
  if (wasdRafId !== null) { cancelAnimationFrame(wasdRafId); wasdRafId = null }
})

onUnmounted(() => {
  stopMapDebug()
  disposed = true
  if (floorHintTimer) clearTimeout(floorHintTimer)
  if (loadSettleTimer) clearTimeout(loadSettleTimer)
  releaseMapTheme?.()
  mapResizeObserver?.disconnect()
  window.removeEventListener('keydown', onWasdKeyDown)
  window.removeEventListener('keyup', onWasdKeyUp)
  if (wasdRafId !== null) cancelAnimationFrame(wasdRafId)
  stopTileRefreshMessage()
  cancelIntro()
  // The intro pauses the shared worker's tile fetcher. A replacement map
  // (e.g. switching to Near Me mid-intro) must be able to fetch its tiles.
  setAutoTileFetchEnabled(true)
  if (pendingSwoopFlyTimeout != null) {
    window.clearTimeout(pendingSwoopFlyTimeout)
    pendingSwoopFlyTimeout = null
  }
  selectedTree.value = null
  stopTreeCardLoading()
  treeTapPulseMarker = null
  if (activeLandmarkPopup) { activeLandmarkPopup.remove(); activeLandmarkPopup = null }
  if (mapRef.value) {
    removeLandmarkLayer(mapRef.value)
    removeCityMarkers(mapRef.value)
  }
  zoomControlLabelEl = null
  landmarkInteractionsBound = false
  globeMarkersBound = false
  releaseSharedPositionWatch?.()
  releaseSharedPositionWatch = null
  mapRef.value?.remove()
  mapRef.value = null
})
</script>

<style scoped>
.map-window-notice,
.map-floor-hint {
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
  width: max-content;
  max-width: calc(100% - 32px);
  padding: 10px 14px;
  border-radius: 12px;
  background: var(--surface-1);
  color: var(--color-ink);
  border: 1px solid rgba(var(--accent-rgb), 0.18);
  box-shadow: 0 10px 24px rgba(7, 10, 11, 0.24);
  font-size: .8rem;
  line-height: 1.45;
  z-index: 6;
}

.map-window-notice {
  bottom: 96px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.map-window-notice button {
  flex: none;
  border: 0;
  background: none;
  color: var(--color-leaf);
  font: inherit;
  font-weight: 700;
  cursor: pointer;
}

.map-floor-hint {
  top: 50%;
  pointer-events: none;
}

.nearby-empty {
  position: absolute;
  top: 126px;
  left: 12px;
  right: 56px;
  max-width: 320px;
  padding: 12px;
  border-radius: 12px;
  background: var(--surface-1);
  color: var(--color-ink);
  font-size: .85rem;
  line-height: 1.5;
  z-index: 5;
}

.tree-map {
  width: 100%;
  height: 100%;
}

/* A desktop opened on a tree shows no ground until its camera stands there. */
.tree-map--placing :deep(.maplibregl-canvas) {
  opacity: 0;
}

:deep(.maplibregl-ctrl-group .maplibregl-ctrl-zoom-level) {
  display: grid;
  place-items: center;
  width: 29px;
  min-height: 29px;
  color: var(--color-leaf);
  background: rgba(var(--surface-rgb), 0.92);
  border-top: 1px solid rgba(var(--accent-rgb), 0.18);
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.18);
  font-size: 0.68rem;
  font-weight: 700;
  line-height: 1;
  pointer-events: none;
  user-select: none;
}

:deep(.maplibregl-ctrl-group) {
  background: rgba(var(--surface-rgb), 0.82);
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  box-shadow: 0 10px 24px rgba(7, 10, 11, 0.24);
}

:deep(.maplibregl-ctrl-group button) {
  background: transparent;
  color: rgba(var(--ink-rgb), 0.82);
}

:deep(.maplibregl-ctrl-group button:hover) {
  background: rgba(var(--accent-rgb), 0.16);
  color: var(--color-ink);
}

.map-loading,
.map-error {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  padding: 12px 24px;
  border-radius: 8px;
  font-size: 0.875rem;
  z-index: 5;
}

.map-loading {
  background: rgba(var(--surface-rgb), 0.9);
  color: var(--color-leaf);
  border: 1px solid rgba(var(--accent-rgb), 0.18);
  box-shadow: 0 18px 36px rgba(7, 10, 11, 0.26);
}

.map-loading--steps {
  padding: 16px 20px;
  border-radius: 14px;
}

.map-refreshing {
  background: rgba(var(--surface-rgb), 0.76);
  font-size: 0.8rem;
}

.map-error {
  background: rgba(183, 28, 28, 0.9);
  color: #ffcdd2;
}

/* The reticle beside "Find Me", on both layouts. */
.locate-icon {
  flex: none;
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
}

.locate-icon-dot {
  fill: currentColor;
  stroke: none;
}

.locate-btn-desktop {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 4;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  /* As tall as the zoom column is wide, so the top row reads as one set. */
  height: 31px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  background: rgba(var(--surface-rgb), 0.82);
  box-shadow: 0 10px 24px rgba(7, 10, 11, 0.24);
  color: rgba(var(--ink-rgb), 0.74);
  font-size: 0.78rem;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.locate-btn-desktop:hover {
  background: rgba(var(--accent-rgb), 0.16);
  color: var(--color-ink);
  border-color: rgba(var(--accent-rgb), 0.32);
}

.locate-btn-desktop.active {
  background: rgba(var(--accent-rgb), 0.22);
  color: var(--color-leaf);
  border-color: rgba(var(--accent-rgb), 0.42);
}

.locate-btn-desktop:disabled {
  opacity: 0.4;
  cursor: default;
  pointer-events: none;
}

.city-selector {
  position: absolute;
  top: 8px;
  left: 8px;
  right: 8px;
  display: flex;
  gap: 4px;
  z-index: 4;
  align-items: center;
}

.city-btn {
  padding: 6px 12px;
  border-radius: 6px;
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  background: rgba(var(--surface-rgb), 0.82);
  color: rgba(var(--ink-rgb), 0.74);
  font-size: 0.78rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
  white-space: nowrap;
  flex-shrink: 0;
}

.city-btn:hover {
  background: rgba(var(--accent-rgb), 0.16);
  color: var(--color-ink);
  border-color: rgba(var(--accent-rgb), 0.32);
}

.city-btn.active {
  background: rgba(var(--accent-rgb), 0.22);
  color: var(--color-leaf);
  border-color: rgba(var(--accent-rgb), 0.42);
}

.city-btn:disabled {
  opacity: 0.4;
  cursor: default;
  pointer-events: none;
}

.city-selector--mobile {
  flex-wrap: nowrap;
  /* The zoom column's own inset, and one 8px gap between everything up here:
     the row stops 8px short of the zoom column (31px wide + 10px margin), and
     the compass puck hangs 8px under its right end (MapCompass.vue). */
  top: 10px;
  left: 10px;
  right: 49px;
  gap: 8px;
}

/* On narrow screens the select must be able to shrink below its desktop
   min-width so the Find Me button stays beside it instead of being pushed
   under the top-right map controls. */
.city-selector--mobile :deep(.city-select) {
  min-width: 0;
  flex: 1 1 auto;
  font-size: 0.78rem;
  padding: 10px 30px 10px 12px;
  background-position: right 10px center;
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
}

.cache-refresh-wrap {
  position: absolute;
  bottom: 10px;
  left: 10px;
  z-index: 4;
  display: flex;
  align-items: center;
  gap: 6px;
}

.map-controls-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 29px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid rgba(var(--accent-rgb), 0.24);
  background: rgba(var(--surface-rgb), 0.86);
  color: var(--color-ink);
  font-family: var(--font-display);
  font-size: 0.74rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

.map-controls-btn:hover {
  background: rgba(var(--accent-rgb), 0.16);
  border-color: rgba(var(--accent-rgb), 0.4);
}

.map-controls-btn svg {
  width: 16px;
  height: 12px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.3;
  stroke-linecap: round;
}

.cache-refresh-btn {
  display: grid;
  place-items: center;
  width: 29px;
  height: 29px;
  padding: 0;
  line-height: 1;
  border-radius: 6px;
  border: 1px solid rgba(var(--accent-rgb), 0.14);
  background: rgba(var(--surface-rgb), 0.74);
  color: rgba(var(--ink-rgb), 0.58);
  font-size: 14px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.cache-refresh-btn:hover {
  background: rgba(var(--accent-rgb), 0.16);
  color: var(--color-ink);
  border-color: rgba(var(--accent-rgb), 0.28);
}

.cache-refresh-btn--on {
  background: rgba(var(--accent-rgb), 0.16);
  color: var(--color-ink);
}

.cache-refresh-btn:disabled {
  opacity: 0.35;
  cursor: default;
}

.cache-refresh-btn-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.cache-refresh-tooltip {
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  font-size: 0.72rem;
  color: rgba(var(--ink-rgb), 0.9);
  background: rgba(var(--surface-rgb), 0.94);
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  border-radius: 5px;
  padding: 3px 8px;
  white-space: nowrap;
  pointer-events: none;
  opacity: 0;
  transition: opacity 0.15s;
}

.cache-refresh-btn-wrap:hover .cache-refresh-tooltip {
  opacity: 1;
}

.db-status-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.db-status-dot {
  font-size: 15px;
  color: var(--color-leaf);
  cursor: default;
  line-height: 1;
}

.db-status-tooltip {
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  font-size: 0.72rem;
  color: rgba(var(--ink-rgb), 0.9);
  background: rgba(var(--surface-rgb), 0.94);
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  border-radius: 5px;
  padding: 3px 8px;
  white-space: nowrap;
  pointer-events: none;
  opacity: 0;
  transition: opacity 0.15s;
}

.db-status-wrap:hover .db-status-tooltip {
  opacity: 1;
}

.map-legend {
  position: absolute;
  bottom: 28px;
  right: 10px;
  background: rgba(var(--surface-rgb), 0.84);
  border: 1px solid rgba(var(--accent-rgb), 0.16);
  border-radius: 8px;
  padding: 8px 12px;
  z-index: 4;
  display: flex;
  flex-direction: column;
  gap: 5px;
  pointer-events: auto;
  max-width: min(320px, calc(100% - 20px));
  max-height: min(50%, 400px);
  overflow-y: auto;
  box-shadow: 0 16px 32px rgba(7, 10, 11, 0.22);
}

.legend-entry {
  display: flex;
  align-items: center;
  gap: 7px;
}

.legend-swatch {
  display: inline-block;
  width: 11px;
  height: 11px;
  border-radius: 50%;
  flex-shrink: 0;
  opacity: 0.9;
}

.legend-label {
  font-size: 0.72rem;
  color: rgba(var(--ink-rgb), 0.84);
  overflow-wrap: anywhere;
}

.legend-scope { display: grid; gap: 5px; font-size: .78rem; overflow-wrap: anywhere; }
.legend-scope > span { color: var(--color-muted); font-size: .72rem; }
.legend-clear { justify-self: start; padding: 6px 0; color: var(--color-leaf); text-decoration: underline; background: none; border: 0; cursor: pointer; }
.legend-color-control { display: grid; gap: 4px; font-size: .72rem; margin: 4px 0; }
.legend-color-control select { min-width: 0; max-width: 100%; color: var(--color-ink); background: rgb(var(--surface-rgb)); border: 1px solid rgba(var(--accent-rgb), 0.32); border-radius: 6px; padding: 5px 6px; }
.legend-heading { font-size: .72rem; }
.tc-shades { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.tc-swatch {
  display: inline-block;
  width: 14px;
  height: 14px;
  border-radius: 3px;
  border: 1px solid rgba(var(--ink-rgb), 0.2);
}

.crown-legend-start {
  border-top: 1px solid rgba(var(--ink-rgb), 0.15);
  margin-top: 3px;
  padding-top: 6px;
}

.legend-crown {
  width: 11px;
  height: 11px;
  box-sizing: border-box;
  border: 1px solid var(--color-leaf);
  border-radius: 50%;
  flex-shrink: 0;
}

.legend-crown--predicted { border-style: dashed; }

/* The mobile bottom action bar (16px inset + ~50px tall buttons) overlays the
   map's lower edge. Lift the OSM/Carto attribution above it, and the legend
   above the attribution, so neither sits behind the buttons. */
.tree-map--mobile :deep(.maplibregl-ctrl-bottom-right),
.tree-map--mobile :deep(.maplibregl-ctrl-bottom-left) {
  bottom: 62px;
}

.map-legend--mobile {
  bottom: 104px;
}

.locate-btn {
  font-size: 0.78rem;
  flex: 0 0 auto;
  /* Match the select's height exactly — the button's own padding left it
     visibly shorter than the dropdown next to it. */
  align-self: stretch;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  line-height: 1;
  box-shadow: 0 10px 24px rgba(7, 10, 11, 0.24);
}

.locate-btn.active {
  background: rgba(var(--accent-rgb), 0.22);
  color: var(--color-leaf);
  border-color: rgba(var(--accent-rgb), 0.42);
}
</style>

<style>
/* ── Tree info card ──────────────────────────────────────────── */

.tree-card {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, calc(-100% - 18px));
  /* Selected-tree actions must sit above the map controls (submit FAB: 20). */
  z-index: 21;
  width: min(840px, calc(100% - 24px));
  max-height: min(420px, 55vh);
  background: linear-gradient(160deg, rgba(var(--surface-raised-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
  border: 1px solid rgba(var(--accent-rgb), 0.18);
  border-radius: 14px;
  box-shadow: 0 18px 50px rgba(0, 0, 0, 0.45);
  color: rgba(var(--ink-rgb), 0.92);
  font-size: 0.8rem;
  display: flex;
  flex-direction: column;
  overflow: visible;
  pointer-events: auto;
}

.tree-card::after {
  content: '';
  position: absolute;
  left: 50%;
  bottom: -9px;
  width: 16px;
  height: 16px;
  transform: translateX(-50%) rotate(45deg);
  background: rgba(var(--surface-rgb), 0.98);
  border-right: 1px solid rgba(var(--accent-rgb), 0.18);
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.18);
}

.tree-card-close {
  background: rgba(var(--ink-rgb), 0.06);
  border: 1px solid rgba(var(--accent-rgb), 0.14);
  border-radius: 50%;
  width: 26px;
  height: 26px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  color: rgba(var(--ink-rgb), 0.58);
  font-size: 0.72rem;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}
.tree-card-close:hover {
  background: rgba(var(--ink-rgb), 0.12);
  color: rgba(var(--ink-rgb), 0.92);
}

.tree-card-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}

.tc-social {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid rgba(var(--accent-rgb), 0.1);
  font-size: 0.8rem;
}

.tc-social-count {
  color: var(--color-leaf);
}

.tc-report-link {
  display: block;
  margin-top: 6px;
  padding: 0;
  background: none;
  border: none;
  color: var(--color-muted);
  font: inherit;
  font-size: 0.76rem;
  text-decoration: underline;
  cursor: pointer;
  text-align: left;
}

.tc-report-link:hover {
  color: var(--color-leaf);
}

.tree-card-checkin,
.tree-card-correction {
  background: var(--color-leaf);
  color: var(--color-on-accent);
  border: 1px solid var(--color-leaf);
  font-family: var(--font-display);
  font-size: 0.68rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  padding: 6px 12px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}

.tree-card-checkin:hover {
  background: transparent;
  color: var(--color-leaf);
}

/* Match the card's quiet, translucent header controls on both themes. */
.tree-card-correction {
  background: rgba(var(--ink-rgb), 0.04);
  color: rgba(var(--ink-rgb), 0.8);
  border-color: rgba(var(--accent-rgb), 0.18);
  border-radius: 6px;
}

.tree-card-correction:hover {
  background: rgba(var(--ink-rgb), 0.09);
  color: rgba(var(--ink-rgb), 0.95);
}

.tree-card-header {
  padding: 9px 12px 8px 16px;
  border-bottom: 1px solid rgba(var(--accent-rgb), 0.1);
  flex-shrink: 0;
}

.tree-card-header-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.tree-card-title-wrap {
  min-width: 0;
  flex: 1;
}

.tree-card-title {
  font-size: 1.08rem;
  font-weight: 700;
  color: var(--color-ink, #edf2eb);
  line-height: 1.2;
}

/* The binomial follows the common name, lighter; only the binomial is
   italic, never the parentheses or a quoted cultivar, by convention. */
.tree-card-binomial {
  font-size: 0.8rem;
  font-weight: 400;
  color: rgba(var(--ink-rgb), 0.58);
}

.tree-card-species {
  font-style: italic;
}

/* Under a notable tree's own name: what it is. */
.tree-card-subtitle {
  font-size: 0.86rem;
  font-weight: 500;
  color: rgba(var(--ink-rgb), 0.78);
  line-height: 1.25;
  margin-top: 2px;
}

.tc-notable {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 8px;
}

.tc-notable-badge {
  align-self: flex-start;
  font-size: 0.68rem;
  font-weight: 600;
  letter-spacing: 0.02em;
  padding: 1px 7px;
  border-radius: 999px;
  color: #00263d;
  background: #38b6ff;
}

.tc-notable-source {
  font-size: 0.72rem;
  color: rgba(var(--ink-rgb), 0.66);
}

/* Three-pane body — side by side on desktop, stacked on mobile */
.tree-card-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr) minmax(0, 1fr);
  gap: 0;
  overflow-y: auto;
  flex: 1;
  min-height: 0;
}

.tree-card-pane {
  min-width: 0;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
}

.tree-card-pane--tree,
.tree-card-pane--species {
  border-right: 1px solid rgba(var(--accent-rgb), 0.08);
}

.tree-card-section-label {
  color: rgba(var(--accent-rgb), 0.52);
  font-size: 0.62rem;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  margin-bottom: 2px;
}

/* Shared grid for label/value pairs */
.tc-grid {
  display: grid;
  grid-template-columns: minmax(min-content, 0.9fr) minmax(0, 1.1fr);
  gap: 4px 10px;
  align-items: start;
}

.tc-label {
  color: rgba(var(--muted-rgb), 0.7);
  font-size: 0.66rem;
  font-weight: 700;
  letter-spacing: 0.07em;
  text-transform: uppercase;
  padding-top: 1px;
}

.tc-hint {
  color: rgba(var(--muted-rgb), 0.75);
  font-size: 0.68rem;
  font-weight: 500;
}

.tc-value {
  min-width: 0;
  overflow-wrap: anywhere;
  color: rgba(var(--ink-rgb), 0.92);
  font-size: 0.8rem;
  font-weight: 600;
  line-height: 1.35;
}

/* Photo carousel */
.tc-photo-wrap--trunk {
  margin-top: 8px;
}

.tc-photo-wrap {
  position: relative;
  border-radius: 6px;
  overflow: hidden;
  line-height: 0;
}

.tc-photo {
  width: 100%;
  height: 160px;
  object-fit: cover;
  display: block;
}

.tc-photo-thumbs {
  display: flex;
  gap: 6px;
  margin-top: 6px;
  overflow-x: auto;
}

.tc-photo-thumb {
  flex: 0 0 auto;
  width: 44px;
  height: 44px;
  padding: 0;
  border: 1px solid rgba(var(--accent-rgb), 0.18);
  background: none;
  cursor: pointer;
}

.tc-photo-thumb--active {
  border-color: var(--color-leaf);
}

.tc-photo-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.tc-photo-footer {
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  padding: 4px 8px;
  background: linear-gradient(transparent, rgba(0, 0, 0, 0.6));
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
}

.tc-photo-count {
  color: rgba(255, 255, 255, 0.9);
  font-size: 0.65rem;
  font-weight: 600;
}

.tc-photo-attr {
  color: rgba(255, 255, 255, 0.85);
  font-size: 0.6rem;
  line-height: 1.3;
  overflow-wrap: break-word;
}

.tc-photo-loading {
  color: rgba(var(--accent-rgb), 0.6);
  font-size: 0.62rem;
  font-style: italic;
}

.tc-photo-placeholder {
  height: 80px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: rgba(var(--ink-rgb), 0.32);
  font-size: 0.76rem;
  font-style: italic;
  border-radius: 6px;
  background: rgba(var(--ink-rgb), 0.03);
}

.tc-description {
  color: rgba(var(--ink-rgb), 0.72);
  font-size: 0.76rem;
  line-height: 1.5;
  margin: 0;
}

/* ── Mobile: stack panes vertically ────────────────────────── */
@media (max-width: 640px) {
  .tree-card {
    width: calc(100% - 16px);
    max-height: 85vh;
    border-radius: 12px;
    overflow: hidden;
  }
  .tree-card-header {
    padding: 10px 12px 8px;
    position: sticky;
    top: 0;
    z-index: 2;
    background: linear-gradient(160deg, rgba(var(--surface-raised-rgb), 0.98), rgba(var(--surface-rgb), 0.98));
  }
  .tree-card-header-main {
    gap: 10px;
  }
  .tree-card-title {
    font-size: 0.96rem;
    line-height: 1.15;
  }
  .tree-card-species {
    margin-top: 2px;
    font-size: 0.72rem;
  }
  .tree-card-close {
    width: 22px;
    height: 22px;
    font-size: 0.64rem;
  }
  .tree-card-body {
    grid-template-columns: 1fr;
    overflow-y: auto;
    min-height: 0;
  }
  .tree-card-pane {
    padding: 10px 12px;
    gap: 6px;
    overflow-y: visible;
  }
  .tree-card-section-label {
    font-size: 0.58rem;
    letter-spacing: 0.1em;
  }
  .tc-grid {
    gap: 3px 8px;
  }
  .tc-label {
    font-size: 0.62rem;
  }
  .tc-value {
    font-size: 0.76rem;
    line-height: 1.3;
  }
  .tc-description {
    font-size: 0.72rem;
    line-height: 1.42;
  }
  .tree-card-pane--tree,
  .tree-card-pane--species {
    border-right: none;
    border-bottom: 1px solid rgba(var(--accent-rgb), 0.08);
  }
  .tc-photo-wrap {
    overflow: visible;
  }
  .tc-photo {
    height: auto;
    min-height: 196px;
    aspect-ratio: 4 / 3;
  }
  .tc-photo-placeholder {
    min-height: 156px;
    height: auto;
  }
}

.landmark-popup .maplibregl-popup-content {
  background: rgba(var(--surface-rgb), 0.94);
  color: rgba(var(--ink-rgb), 0.92);
  border: 1px solid rgba(var(--accent-rgb), 0.22);
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 0.78rem;
  font-weight: 600;
  line-height: 1.4;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.5);
  pointer-events: none;
}

.landmark-popup .maplibregl-popup-tip {
  border-top-color: rgba(var(--surface-rgb), 0.94);
}

.user-location-marker {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--color-leaf);
  border: 2px solid #fff;
  box-shadow: 0 0 0 0 rgba(var(--accent-rgb), 0.46);
  animation: user-location-pulse 2s infinite;
}

/* Desktop with Street View open: the card docks down the left, panes
   stacked, beside the Street View panel (StreetViewDialog, docked). */
:root { --tree-dock-width: min(420px, 36vw); }
.tree-card.tree-card--docked {
  position: fixed;
  top: 16px;
  left: 16px;
  bottom: 16px;
  width: var(--tree-dock-width);
  max-height: none;
  transform: none;
  z-index: 150;
  overflow: hidden;
}
.tree-card--docked::after { display: none; }
.tree-card--docked .tree-card-body { grid-template-columns: 1fr; overflow-y: auto; }
.tree-card--docked .tree-card-pane { overflow: visible; }
.tree-card--docked .tree-card-pane--tree,
.tree-card--docked .tree-card-pane--species { border-right: none; border-bottom: 1px solid rgba(var(--accent-rgb), 0.08); }

/* Mobile: the card is a full-screen sheet, open the moment a tree is tapped. */
.tree-card.tree-card--sheet {
  position: fixed;
  inset: 0;
  z-index: 130;
  width: auto;
  max-height: none;
  transform: none;
  border: none;
  border-radius: 0;
  box-shadow: none;
  padding: env(safe-area-inset-top, 0px) env(safe-area-inset-right, 0px) env(safe-area-inset-bottom, 0px) env(safe-area-inset-left, 0px);
  overflow: hidden;
  background: rgb(var(--surface-rgb));
}
.tree-card--sheet::after { display: none; }
.tree-card--sheet .tree-card-header { padding: 9px 12px 8px 16px; }
.tree-card--sheet .tree-card-body { flex: 1 1 auto; min-height: 0; grid-template-columns: 1fr; overflow-y: auto; }
.tree-card--sheet .tree-card-close { width: 44px; height: 44px; font-size: 1rem; flex: 0 0 auto; }
.tree-card--sheet.tree-card--loading { justify-content: flex-start; }

.map-tap-ring {
  position: absolute;
  width: 36px;
  height: 36px;
  margin: -18px 0 0 -18px;
  border-radius: 50%;
  border: 3px solid rgba(var(--ink-rgb), 0.7);
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.8);
  pointer-events: none;
  z-index: 2;
  animation: map-tap-ring 0.65s ease-out forwards;
}
.map-tap-ring--hit {
  border-color: var(--color-leaf);
  background: rgba(var(--accent-rgb), 0.3);
}
@keyframes map-tap-ring {
  0% { transform: scale(0.7); opacity: 1; }
  50% { opacity: 1; }
  100% { transform: scale(1.15); opacity: 0; }
}

/* Immediate tap acknowledgement while the tree card's query runs. */
.tree-tap-pulse {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: rgba(var(--accent-rgb), 0.35);
  border: 2px solid var(--color-leaf);
  pointer-events: none;
  animation: tree-tap-pulse 0.9s ease-out infinite;
}

@keyframes tree-tap-pulse {
  0% { box-shadow: 0 0 0 0 rgba(var(--accent-rgb), 0.6); transform: scale(0.7); }
  30% { transform: scale(1); }
  100% { box-shadow: 0 0 0 16px rgba(var(--accent-rgb), 0); transform: scale(1); }
}

.tree-card--loading .tree-card-header {
  border-bottom: none;
}

.tree-card-loading {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1 1 auto;
  min-width: 0;
  color: rgba(var(--ink-rgb), 0.72);
  font-size: 0.82rem;
}

.tree-card-spinner {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  border-radius: 50%;
  border: 2px solid rgba(var(--accent-rgb), 0.2);
  border-top-color: var(--color-leaf);
  animation: tree-card-spin 0.7s linear infinite;
}

@keyframes tree-card-spin {
  to { transform: rotate(360deg); }
}

@media (prefers-reduced-motion: reduce) {
  .tree-tap-pulse { animation: none; }
  .map-tap-ring { animation: none; }
  .tree-card-spinner { animation-duration: 1.6s; }
}

@keyframes user-location-pulse {
  0% { box-shadow: 0 0 0 0 rgba(var(--accent-rgb), 0.46); }
  70% { box-shadow: 0 0 0 10px rgba(var(--accent-rgb), 0); }
  100% { box-shadow: 0 0 0 0 rgba(var(--accent-rgb), 0); }
}
</style>

<style scoped>
.tc-prediction-note { font-size: 12px; line-height: 1.5; color: rgba(var(--ink-rgb), .65); margin: 0 0 12px; }
.tc-unknown-tree { display: flex; flex-direction: column; align-items: center; color: rgba(var(--ink-rgb), .65); font-size: 11px; }
.tc-unknown-tree-symbol { display: grid; place-items: center; font-size: 120px; font-weight: 300; line-height: 1; color: rgba(var(--ink-rgb), .32); }
.sprite-radar {
  display: block;
  width: 160px;
  height: 160px;
  margin: 4px auto 0;
  border-radius: 4px;
}
.sprite-debug {
  position: absolute;
  left: 50%;
  top: 8px;
  transform: translateX(-50%);
  z-index: 5;
  padding: 3px 8px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.7);
  color: #fff;
  font: 11px/1.4 ui-monospace, monospace;
  /* Wraps on a narrow map rather than running under the controls. */
  width: max-content;
  max-width: calc(100% - 140px);
  text-align: center;
  pointer-events: none;
}
.sprite-debug-control {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  margin: 3px 0;
  pointer-events: auto;
}
.sprite-debug-control select,
.sprite-debug-control input,
.sprite-debug-control button {
  font: inherit;
  color-scheme: dark;
  color: #fff;
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.35);
  border-radius: 3px;
  padding: 1px 4px;
}
.sprite-debug-control option {
  color: #000;
}
</style>
