<script setup lang="ts">
import { computed } from 'vue'
import { treeArtwork, TREE_TRUNK_COLOR, type TreeShape } from '../lib/treeArtwork'
import { artworkBase, formatScaleLength, PERSON_HEIGHT_M, scaleNote, type TreeScale } from '../lib/treeScale'

/**
 * The tree drawn to scale beside a person, with its height and spread: the form's own side drawing
 * (lib/treeArtwork), stretched to the tree's size. After the species pages' size study on the
 * arborary.world site.
 */
const props = defineProps<{ scale: TreeScale; color?: string }>()

const VIEW_W = 260, VIEW_H = 150, GROUND = 124, TREE_X = 122, PERSON_X = 232
const MAX_TREE_H = 100, MAX_TREE_W = 170

const layout = computed(() => {
  const { widthM, heightM, form } = props.scale
  // Pixels a metre: the tree fills its box, never so small the person towers out of the frame.
  const s = Math.min(MAX_TREE_H / Math.max(heightM, PERSON_HEIGHT_M), MAX_TREE_W / widthM)
  const art = treeArtwork(form)
  const base = artworkBase(form)
  const w = widthM * s, h = heightM * s
  // The drawing's cell, stretched so its crown is w wide and its top-to-foot is h tall, the foot on the ground.
  const sx = w / art.crownFraction, sy = h / (base - art.crownTop)
  return { s, w, h, art, transform: `translate(${TREE_X - 0.5 * sx} ${GROUND - base * sy}) scale(${sx} ${sy})`, person: PERSON_HEIGHT_M * s }
})

function shapePath(shape: TreeShape): string {
  if (shape.kind === 'polygon') return `M${shape.points.map(([x, y]) => `${x} ${y}`).join('L')}Z`
  const { x, y, rx, ry } = shape
  return `M${x - rx} ${y}a${rx} ${ry} 0 1 0 ${2 * rx} 0a${rx} ${ry} 0 1 0 ${-2 * rx} 0Z`
}
// One path a shape: shapes drawn as one path cut holes where opposite windings overlap.
const trunk = computed(() => layout.value.art.trunk.map(shapePath))
const foliage = computed(() => layout.value.art.foliage.map(shapePath))
const heightLabel = computed(() => formatScaleLength(props.scale.heightM, props.scale.heightSource))
const widthLabel = computed(() => formatScaleLength(props.scale.widthM, props.scale.widthSource))
const note = computed(() => scaleNote(props.scale))
</script>

<template>
  <figure class="tree-scale" data-testid="tree-scale">
    <svg :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`" role="img" :aria-label="`About ${heightLabel.replace('~', '')} tall and ${widthLabel.replace('~', '')} across, beside a ${PERSON_HEIGHT_M} m person`">
      <path class="tree-scale__ground" :d="`M14 ${GROUND} H${VIEW_W - 8}`" />
      <g :transform="layout.transform">
        <path v-for="(d, i) in trunk" :key="`t${i}`" :d="d" :fill="TREE_TRUNK_COLOR" />
        <path v-for="(d, i) in foliage" :key="`f${i}`" :d="d" :fill="color ?? '#5f9a5c'" />
      </g>
      <!-- A person 1.75 m tall, 24 units in their own drawing (as on the species pages). -->
      <g class="tree-scale__person" :transform="`translate(${PERSON_X} ${GROUND - layout.person}) scale(${layout.person / 24})`">
        <path d="M-.6 .2 C-2.8 -.1 -3 3.5 -1.2 4 Q.6 4.5 1.1 2.2 Q1.4 .3 -.6 .2 M-.8 4.8 L-.9 5.8" />
        <path d="M-3 6.7 Q-.6 5.4 1.8 6.4 L1.2 13.7 Q-.2 14.3 -2 13.7 Z M-3 6.7 Q-4.2 10 -4 14 M1.8 6.4 Q3.1 9.8 3.2 13.8" />
        <path d="M-1.5 14 Q-1.2 18.7 -2.4 23.7 L-3.6 24 M1 14 Q1 18 2.6 23.8 H3.8" />
      </g>
      <g class="tree-scale__measure">
        <path :d="`M22 ${GROUND - layout.h} H30 M26 ${GROUND - layout.h} V${GROUND} M22 ${GROUND} H30`" />
        <text :transform="`translate(15 ${GROUND - layout.h / 2}) rotate(-90)`">{{ heightLabel }}</text>
        <path :d="`M${TREE_X - layout.w / 2} ${GROUND + 6} V${GROUND + 12} M${TREE_X - layout.w / 2} ${GROUND + 9} H${TREE_X + layout.w / 2} M${TREE_X + layout.w / 2} ${GROUND + 6} V${GROUND + 12}`" />
        <text :x="TREE_X" :y="GROUND + 23">{{ widthLabel }}</text>
        <text :x="PERSON_X" :y="GROUND + 23">{{ PERSON_HEIGHT_M }} m</text>
      </g>
    </svg>
    <figcaption v-if="note" class="tree-scale__note">{{ note }}</figcaption>
  </figure>
</template>

<style scoped>
.tree-scale { margin: 0.6rem 0 0.2rem; }
.tree-scale svg { display: block; width: 100%; max-width: 320px; height: auto; margin: 0 auto; overflow: visible; }
.tree-scale__ground, .tree-scale__measure path, .tree-scale__person { fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; }
.tree-scale__ground { opacity: 0.35; stroke-width: 0.8; }
.tree-scale__measure path { stroke-width: 0.8; opacity: 0.7; }
.tree-scale__person { stroke-width: 1; opacity: 0.85; }
.tree-scale__person path { vector-effect: non-scaling-stroke; }
.tree-scale text { fill: currentColor; opacity: 0.75; stroke: none; text-anchor: middle; font-size: 10px; }
.tree-scale__note { margin-top: 0.25rem; font-size: 0.7rem; opacity: 0.65; text-align: center; }
</style>
