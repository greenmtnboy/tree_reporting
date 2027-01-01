import type { CityCode } from './useMapData'

export type DashboardContextSource = {
  alias: string
  contents: string
}

export type DashboardContextParameters = {
  active_city: string
  active_city_ecoregion: number
  active_city_usda_zone: number
  active_city_biome: string
  active_city_realm: string
}

const UNKNOWN_ECOREGION_ID = -1
const UNKNOWN_USDA_ZONE = -1

const CITY_DASHBOARD_CONTEXT: Record<
  CityCode,
  { ecoregionId: number; usdaZone: number; biome: string; realm: string }
> = {
  // >>> sync_cities: dashboard context
  ARBUE: {
    ecoregionId: 576, // Humid Pampas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'neotropical',
  },
  ATVIE: {
    ecoregionId: 674, // Pannonian mixed forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  AUADL: {
    ecoregionId: 200, // Flinders-Lofty montane woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'australasia',
  },
  AUBAL: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUBSD: {
    ecoregionId: 206, // Southwest Australia woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'australasia',
  },
  AUBXG: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUCBR: {
    ecoregionId: 168, // Eastern Australian temperate forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUCKB: {
    ecoregionId: 206, // Southwest Australia woodlands
    usdaZone: 11,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'australasia',
  },
  AUCOL: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUGEE: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AULST: {
    ecoregionId: 178, // Tasmanian temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AULTV: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUMEL: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUMRS: {
    ecoregionId: 176, // Southeast Australia temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUPER: {
    ecoregionId: 206, // Southwest Australia woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'australasia',
  },
  AUSHT: {
    ecoregionId: 192, // Southeast Australia temperate savanna
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'australasia',
  },
  AUSYD: {
    ecoregionId: 168, // Eastern Australian temperate forests
    usdaZone: 10,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  AUWOD: {
    ecoregionId: 192, // Southeast Australia temperate savanna
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'australasia',
  },
  BEAAR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEANR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEBKZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEBRS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEEDE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEGNT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEHEM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEKAP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEKON: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEMOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BESCT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BESTB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEWIJ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BEWOM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  BRNIT: {
    ecoregionId: 500, // Serra do Mar coastal forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  BRVIX: {
    ecoregionId: 442, // Bahia coastal forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  CAAJX: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CABAR: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CABUR: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CACAL: {
    ecoregionId: 394, // Montana Valley and Foothill grasslands
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CAEDM: {
    ecoregionId: 386, // Canadian Aspen forests and parklands
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CAFRE: {
    ecoregionId: 335, // Gulf of St. Lawrence lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAFSJ: {
    ecoregionId: 376, // Mid-Canada Boreal Plains forests
    usdaZone: 3,
    biome: 'Boreal Forests/Taiga',
    realm: 'nearctic',
  },
  CAGLP: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAHAM: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAHFX: {
    ecoregionId: 338, // New England-Acadian forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAKEL: {
    ecoregionId: 362, // Okanogan dry forests
    usdaZone: 7,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAKGN: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAKIT: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CALDN: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CALET: {
    ecoregionId: 396, // Northern Shortgrass prairie
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CALNG: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CALON: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAMHT: {
    ecoregionId: 396, // Northern Shortgrass prairie
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CAMIS: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAMON: {
    ecoregionId: 335, // Gulf of St. Lawrence lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAMPR: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAMTL: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CANWE: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAOAK: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAOTT: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAPEN: {
    ecoregionId: 362, // Okanogan dry forests
    usdaZone: 6,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAPRG: {
    ecoregionId: 350, // Central British Columbia Mountain forests
    usdaZone: 3,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAQUE: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 4,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CARED: {
    ecoregionId: 386, // Canadian Aspen forests and parklands
    usdaZone: 3,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CASRY: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CATOR: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAVAN: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAVIC: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 9,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  CAWAT: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAWHI: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAWLD: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CAWPG: {
    ecoregionId: 397, // Northern Tallgrass prairie
    usdaZone: 3,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  CAYRK: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  CHBAS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  CHBRN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  CHGVA: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  CHZUR: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  CLNUN: {
    ecoregionId: 563, // Valdivian temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'neotropical',
  },
  CLVIT: {
    ecoregionId: 563, // Valdivian temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'neotropical',
  },
  COBGA: {
    ecoregionId: 477, // Magdalena Valley montane forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  COBOG: {
    ecoregionId: 477, // Magdalena Valley montane forests
    usdaZone: 10,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  COIBE: {
    ecoregionId: 477, // Magdalena Valley montane forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  COPEI: {
    ecoregionId: 448, // Cauca Valley montane forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  COSAB: {
    ecoregionId: 477, // Magdalena Valley montane forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'neotropical',
  },
  CZPRG: {
    ecoregionId: 654, // Central European mixed forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEALP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEBDH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEBER: {
    ecoregionId: 654, // Central European mixed forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DECGN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEDIN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEDTM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEDUI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEEMM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEFRA: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEHAM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEHMK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEHUX: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEISS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEKEV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEKLE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEKLF: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEKRE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DELEJ: {
    ecoregionId: 654, // Central European mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEMOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEMST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DENKV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DENOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DERHB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEROS: {
    ecoregionId: 647, // Baltic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DESCB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DESOB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DESWT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEVIE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEVOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEWES: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEWUE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DEXAN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  DKCPH: {
    ecoregionId: 647, // Baltic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  ESBCN: {
    ecoregionId: 799, // Northeast Spain and Southern France Mediterranean forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  ESMAD: {
    ecoregionId: 793, // Iberian sclerophyllous and semi-deciduous forests
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  FIHEL: {
    ecoregionId: 717, // Scandinavian and Russian taiga
    usdaZone: 6,
    biome: 'Boreal Forests/Taiga',
    realm: 'palearctic',
  },
  FRBES: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRBOD: {
    ecoregionId: 648, // Cantabrian mixed forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRGNB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRLYO: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRMPL: {
    ecoregionId: 799, // Northeast Spain and Southern France Mediterranean forests
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  FRNTE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRPAR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRRNS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRSXB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  FRTLS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBBFS: {
    ecoregionId: 651, // Celtic broadleaf forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBBRS: {
    ecoregionId: 663, // English Lowlands beech forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBBSK: {
    ecoregionId: 663, // English Lowlands beech forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBEDI: {
    ecoregionId: 651, // Celtic broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBFAR: {
    ecoregionId: 663, // English Lowlands beech forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBLON: {
    ecoregionId: 663, // English Lowlands beech forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBNOT: {
    ecoregionId: 651, // Celtic broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GBYRK: {
    ecoregionId: 651, // Celtic broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  GRATH: {
    ecoregionId: 785, // Aegean and Western Turkey sclerophyllous and mixed forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  GRMLO: {
    ecoregionId: 785, // Aegean and Western Turkey sclerophyllous and mixed forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  GRSAN: {
    ecoregionId: 785, // Aegean and Western Turkey sclerophyllous and mixed forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  HKHKG: {
    ecoregionId: 268, // South China-Vietnam subtropical evergreen forests
    usdaZone: 11,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'indo_malay',
  },
  IEFIN: {
    ecoregionId: 651, // Celtic broadleaf forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  ILHOD: {
    ecoregionId: 791, // Eastern Mediterranean conifer-broadleaf forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  ILTLV: {
    ecoregionId: 791, // Eastern Mediterranean conifer-broadleaf forests
    usdaZone: 11,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  INBLR: {
    ecoregionId: 298, // South Deccan Plateau dry deciduous forests
    usdaZone: 12,
    biome: 'Tropical & Subtropical Dry Broadleaf Forests',
    realm: 'indo_malay',
  },
  INPNQ: {
    ecoregionId: 296, // Narmada Valley dry deciduous forests
    usdaZone: 11,
    biome: 'Tropical & Subtropical Dry Broadleaf Forests',
    realm: 'indo_malay',
  },
  ITMIL: {
    ecoregionId: 675, // Po Basin mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  JPTYO: {
    ecoregionId: 682, // Taiheiyo evergreen forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRDAE: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRGOY: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRGUR: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRGWC: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRHNM: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRNYJ: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRSEL: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  KRUJB: {
    ecoregionId: 655, // Central Korean deciduous forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBAU: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBCH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBDF: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBEE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBET: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBIW: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBKE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBRE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBSN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBTF: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBUS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBUU: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUBZF: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUCEL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUCNS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUCOL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUCTN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUDDE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUDIE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUDIP: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUDLM: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUDUD: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUECH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUEDE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUESS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUETT: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUEZD: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUEZT: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUFEE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUFLS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUFLW: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUFRS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUFSB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUGAR: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUGRB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUGSD: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUGVC: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUHAB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUHEL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUHES: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUHFN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUJEU: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUJGG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKAY: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKHL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKII: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKOP: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKRH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUKRJ: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULDL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULEL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULIN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULNG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULUX: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LULWR: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMBS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMDC: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMME: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMRT: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMRZ: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUMTN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUNAN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUNOU: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUPRH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUPRZ: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUPTN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUPTT: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LURBH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LURDN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUREI: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUREM: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LURKM: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUROE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LURSP: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LURUM: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSAN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSBD: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSCH: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSCR: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSEL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSFG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSKK: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSSG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSTE: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSTG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSTN: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUSWL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUTDL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUTRO: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUUSL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUVIA: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUVIC: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWEI: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWET: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWIL: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWLB: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWLF: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWLG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWNG: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  LUWNS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  MYIPU: {
    ecoregionId: 265, // Peninsular Malaysian rain forests
    usdaZone: 13,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'indo_malay',
  },
  MYJHB: {
    ecoregionId: 265, // Peninsular Malaysian rain forests
    usdaZone: 13,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'indo_malay',
  },
  NLAAC: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAAH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAAM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLABL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLACK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAER: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLALK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLALM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLALT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAME: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAML: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAMS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAMV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAPE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAPN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLARN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLASS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLAWD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBAR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBCK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBEE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBEL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBEQ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBER: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBEV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBEY: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBGN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBLA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBLL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBMD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBNN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBNS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBOO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBRX: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBSL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBUK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBUN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBUR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBXT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLBZM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLCAS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLCOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLCPI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLCRK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLCUB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDAL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDAN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDBI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDEU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDEV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDFM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDHR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDIJ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDIM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDLF: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDOI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDON: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDRE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDRM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDRO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDRU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLDUI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEDE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEEM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEES: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEEZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEIJ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEIN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLELB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEMM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLENK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLENS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEPE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLERM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLESU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLETT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLEVO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGBA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGEN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGIZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOF: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGOU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGRQ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGTB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLGUL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHAG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHAR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHBG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHDB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHDE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHEL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHEN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHES: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHEZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHGL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHIA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHIL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHKE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHKH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHKN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHLM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHLO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHMS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHOG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHOU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHOV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHRD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHRL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHRN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHRV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHSA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHTB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHTM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHTW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHUI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHUL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHUM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHVK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHVS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLHXG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLIJI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLIKL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKAI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKAM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKER: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKLL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKOL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKPL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKRI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLKWK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLAF: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLAM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLAN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLAR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLCH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLDD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLDL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLEU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLEY: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLID: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLIR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLOS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLOZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLPK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLSG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLSV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLTE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLLWR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMDD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMDF: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMDL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMDM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMDR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMEI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMEP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMGW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMID: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMNT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMOL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMOO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMRN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMSL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLMTL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNBN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNBW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNIJ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNKK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNOA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNOO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNOP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNOQ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNOV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNRW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNUE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNUN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNWG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLNWK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOAT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOBK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLODW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOGE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOIH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOIW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOLB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOLZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOMD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOMM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOOL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOOS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOPT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOSS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOSZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOUD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOUT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOVE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLOWI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPAP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPEE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPEK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPIN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPTN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLPUM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLQCT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLQDG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLQDS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRCP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRDM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLREW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRHD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRHE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRID: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRIH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRNK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLROE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLROO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRTM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRVE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRWD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRYS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLRZD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSBC: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSBR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSCH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSCI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSEW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSIG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSIM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSIN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSLD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSLS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSML: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSMO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSOM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSRP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSTE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSTH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSTI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSTK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSUD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSVT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLSWD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTBB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTEX: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTEY: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTHO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTIE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTLB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTNO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTNZ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTSL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTWT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLTYT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLUIT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLURK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLUTC: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLUTG: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLUTR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVAL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVDH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVDL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVDM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVEE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVEL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVEN: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVER: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVGT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVIJ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVLA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVLI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVLK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVLL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVLS: {
    ecoregionId: 686, // Western European broadleaf forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVNR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVOO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVOS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLVRS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWAA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWAD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWBD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWCH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWDB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWDH: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWES: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWET: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWEV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWGW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWID: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWIM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWLK: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWMW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWOD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWOE: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWOM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWOR: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWRT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWSB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWSS: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWSW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWTL: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWTV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLWTW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZBQ: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZDP: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZDV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZEV: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZEW: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZIT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZLB: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZOU: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZST: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZTM: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZUD: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZUT: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZWA: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZWI: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NLZWO: {
    ecoregionId: 664, // European Atlantic mixed forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'palearctic',
  },
  NZCHC: {
    ecoregionId: 190, // Canterbury-Otago tussock grasslands
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'australasia',
  },
  NZHAS: {
    ecoregionId: 171, // New Zealand North Island temperate forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  NZWLG: {
    ecoregionId: 171, // New Zealand North Island temperate forests
    usdaZone: 10,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'australasia',
  },
  PTLIS: {
    ecoregionId: 805, // Southwest Iberian Mediterranean sclerophyllous and mixed forests
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'palearctic',
  },
  SGSIN: {
    ecoregionId: 265, // Peninsular Malaysian rain forests
    usdaZone: 13,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'indo_malay',
  },
  TWTPE: {
    ecoregionId: 283, // Taiwan subtropical evergreen forests
    usdaZone: 11,
    biome: 'Tropical & Subtropical Moist Broadleaf Forests',
    realm: 'indo_malay',
  },
  USAAC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USACO: {
    ecoregionId: 402, // Western shortgrass prairie
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USALX: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USANP: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USARC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USARL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USATH: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USATL: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USAUR: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USAUS: {
    ecoregionId: 401, // Texas blackland prairies
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBAK: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBAL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBCO: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBEB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBEL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBEV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBFS: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBIR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBIS: {
    ecoregionId: 396, // Northern Shortgrass prairie
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBKL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBKV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBLB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBLT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBND: {
    ecoregionId: 354, // Eastern Cascades forests
    usdaZone: 6,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  USBNV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBOI: {
    ecoregionId: 434, // Snake-Columbia shrub steppe
    usdaZone: 7,
    biome: 'Deserts & Xeric Shrublands',
    realm: 'nearctic',
  },
  USBOS: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBOU: {
    ecoregionId: 402, // Western shortgrass prairie
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBOW: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBRA: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBRK: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBRL: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBRS: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBSH: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBTR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBTV: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USBVD: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBVH: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USBVN: {
    ecoregionId: 403, // Willamette Valley oak savanna
    usdaZone: 8,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBWD: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBWH: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USBZN: {
    ecoregionId: 394, // Montana Valley and Foothill grasslands
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCAM: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCAN: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCCF: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCCH: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCCT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCCW: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCHE: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCHH: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCHT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCHV: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCHY: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCLF: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCLM: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCLT: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCLW: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCMD: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCMO: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCMR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCNL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCOL: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USCPB: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCPK: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCRS: {
    ecoregionId: 581, // Everglades flooded grasslands
    usdaZone: 11,
    biome: 'Flooded Grasslands & Savannas',
    realm: 'neotropical',
  },
  USCTC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USCUP: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USCVL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USDAN: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USDED: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USDEN: {
    ecoregionId: 402, // Western shortgrass prairie
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USDHT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USDLY: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USDUN: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USDUR: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 8,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USDVN: {
    ecoregionId: 388, // Central Tallgrass prairie
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USEBR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USEDM: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USEHB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USELN: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USEPA: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USESC: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USEUG: {
    ecoregionId: 403, // Willamette Valley oak savanna
    usdaZone: 8,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USEVE: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USEVN: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USFCH: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USFFX: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USFHT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USFMH: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USFMT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USFRX: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USFSD: {
    ecoregionId: 388, // Central Tallgrass prairie
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USFTC: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USFXC: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USGBT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USGEC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USGEG: {
    ecoregionId: 361, // Northern Rockies conifer forests
    usdaZone: 6,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  USGIL: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USGJT: {
    ecoregionId: 429, // Colorado Plateau shrublands
    usdaZone: 7,
    biome: 'Deserts & Xeric Shrublands',
    realm: 'nearctic',
  },
  USGLD: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USGPK: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USGTB: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USGUL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USHBH: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USHIN: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USHLB: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USHMB: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USHOU: {
    ecoregionId: 384, // Western Gulf coastal grasslands
    usdaZone: 9,
    biome: 'Tropical & Subtropical Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USHRN: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USHUL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USHWC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USHYT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USIES: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USIND: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USKNC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USKNS: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USLAH: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USLAL: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USLAN: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USLAR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USLAS: {
    ecoregionId: 433, // Mojave desert
    usdaZone: 9,
    biome: 'Deserts & Xeric Shrublands',
    realm: 'nearctic',
  },
  USLAX: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USLGT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USLKS: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USLOU: {
    ecoregionId: 336, // Interior Plateau US Hardwood Forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USLRL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USLSV: {
    ecoregionId: 402, // Western shortgrass prairie
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USLVH: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USLVL: {
    ecoregionId: 402, // Western shortgrass prairie
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USLYF: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USLYN: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USLYT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMAD: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMBH: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMCI: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMDR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMED: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMES: {
    ecoregionId: 435, // Sonoran desert
    usdaZone: 10,
    biome: 'Deserts & Xeric Shrublands',
    realm: 'nearctic',
  },
  USMGC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMGH: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMHD: {
    ecoregionId: 397, // Northern Tallgrass prairie
    usdaZone: 4,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMIL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMLB: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMLD: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMNP: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMPT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMRN: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMRS: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USMSD: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMSN: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMSO: {
    ecoregionId: 394, // Montana Valley and Foothill grasslands
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMSR: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMTR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USMTV: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMVL: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USMYV: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNAH: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNAP: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNBW: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNCC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNCR: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNEE: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNOL: {
    ecoregionId: 337, // Mississippi lowland forests
    usdaZone: 9,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNPT: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNPV: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNRB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USNVT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USNWT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USNYC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USOAK: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USOKP: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USOLD: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USONT: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USOPK: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USOSW: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USOXR: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USPAO: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USPAS: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USPCF: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USPEA: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USPGC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPHL: {
    ecoregionId: 393, // Mid-Atlantic US coastal savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPIE: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPIN: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPIT: {
    ecoregionId: 329, // Appalachian mixed mesophytic forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USPLF: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 6,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPLN: {
    ecoregionId: 401, // Texas blackland prairies
    usdaZone: 8,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPLV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USPOR: {
    ecoregionId: 403, // Willamette Valley oak savanna
    usdaZone: 8,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPSL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USPTV: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USPVD: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USPWM: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USQCY: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USRAL: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USRDL: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USRDN: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USRDS: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USREV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USRIC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USRKV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USROC: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USROS: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USRVP: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USRWC: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSAC: {
    ecoregionId: 385, // California Central Valley grasslands
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSAF: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSAL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSAN: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSAU: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSBR: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSCL: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSCR: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSEA: {
    ecoregionId: 364, // Puget lowland forests
    usdaZone: 8,
    biome: 'Temperate Conifer Forests',
    realm: 'nearctic',
  },
  USSEM: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSFO: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSGE: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSJC: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSLM: {
    ecoregionId: 403, // Willamette Valley oak savanna
    usdaZone: 8,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSLP: {
    ecoregionId: 343, // Upper Midwest US forest-savanna transition
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSLT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSMO: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSMQ: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSMS: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSMT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSNA: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSNV: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSOM: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSOU: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSPB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSPE: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSPF: {
    ecoregionId: 340, // Ozark Highlands mixed forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSPL: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSRF: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSRQ: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSRS: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSRT: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 9,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSSF: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USSTO: {
    ecoregionId: 387, // Central US forest-grasslands transition
    usdaZone: 5,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USSWA: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USSYR: {
    ecoregionId: 334, // Eastern Great Lakes lowland forests
    usdaZone: 5,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USTEM: {
    ecoregionId: 435, // Sonoran desert
    usdaZone: 10,
    biome: 'Deserts & Xeric Shrublands',
    realm: 'nearctic',
  },
  USTIB: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USTKP: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USTPS: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USTRE: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USUAR: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USUMB: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USUPK: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USVEN: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USVNA: {
    ecoregionId: 330, // Appalachian Piedmont forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USVNC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 10,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USWAS: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 7,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  USWAT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWDS: {
    ecoregionId: 423, // California interior chaparral and woodlands
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USWEL: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWEY: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWGV: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWHO: {
    ecoregionId: 422, // California coastal sage and chaparral
    usdaZone: 10,
    biome: 'Mediterranean Forests, Woodlands & Scrub',
    realm: 'nearctic',
  },
  USWLT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWNC: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWNT: {
    ecoregionId: 339, // Northeast US Coastal forests
    usdaZone: 7,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USWTV: {
    ecoregionId: 342, // Southern Great Lakes forests
    usdaZone: 6,
    biome: 'Temperate Broadleaf & Mixed Forests',
    realm: 'nearctic',
  },
  USZAC: {
    ecoregionId: 399, // Southeast US conifer savannas
    usdaZone: 9,
    biome: 'Temperate Grasslands, Savannas & Shrublands',
    realm: 'nearctic',
  },
  // <<< sync_cities: dashboard context
}

function escapeStringLiteral(value: string) {
  return value.replace(/'/g, "''")
}

export function getCityEcoregionId(city: CityCode | null): number {
  if (!city) {
    return UNKNOWN_ECOREGION_ID
  }
  return CITY_DASHBOARD_CONTEXT[city]?.ecoregionId ?? UNKNOWN_ECOREGION_ID
}

export function getCityUsdaZone(city: CityCode | null): number {
  if (!city) {
    return UNKNOWN_USDA_ZONE
  }
  return CITY_DASHBOARD_CONTEXT[city]?.usdaZone ?? UNKNOWN_USDA_ZONE
}

export function getCityBiome(city: CityCode | null): string {
  if (!city) {
    return 'Unknown'
  }
  return CITY_DASHBOARD_CONTEXT[city]?.biome ?? 'Unknown'
}

export function getCityRealm(city: CityCode | null): string {
  if (!city) {
    return 'unknown'
  }
  return CITY_DASHBOARD_CONTEXT[city]?.realm ?? 'unknown'
}

export function buildDashboardContextParameters(city: CityCode | null): DashboardContextParameters {
  return {
    active_city: city ?? 'ALL',
    active_city_ecoregion: getCityEcoregionId(city),
    active_city_usda_zone: getCityUsdaZone(city),
    active_city_biome: getCityBiome(city),
    active_city_realm: getCityRealm(city),
  }
}

export function buildDashboardContextSource(city: CityCode | null): DashboardContextSource {
  const context = buildDashboardContextParameters(city)
  const escapedCity = escapeStringLiteral(context.active_city)
  const activeCityBiome = escapeStringLiteral(context.active_city_biome)
  const activeCityRealm = escapeStringLiteral(context.active_city_realm)

  return {
    alias: 'dashboard_context',
    // `tree_info` is imported explicitly rather than inherited through
    // `tree_enrichment`, which used to import it. Enrichment is now
    // species-only, because that import also decided what its *refresh job*
    // built — see the header of data/raw/tree_enrichment.preql. The import has
    // to be here, and it has to be `tree_info` rather than the cross-city
    // rollup: tree_info brings the seventeen per-city models with it, and it is
    // their `complete where city = 'X'` partitions that let the planner answer
    // a single-city query from that city's parquet instead of downloading the
    // whole 1.4M-row rollup into the browser. `trilogy-smoketest.test.ts`
    // asserts the per-city choice for exactly this reason.
    //
    // `tree_rollup_source` is the (city, species) count summary: a chart that
    // is a tree count by species, or by anything that hangs off species, is
    // re-summed from its ~15k rows instead of reading the city's tree file.
    // A query it cannot answer still plans against the trees.
    //
    // The ecoregion dimension is here in two roles. `ecoregion_info` binds the
    // plain `ecoregion_id`, `biome` and `realm`, which `tree_enrichment` merges
    // a species' native ecoregions into. `city_ecoregion` imports it again as
    // `home`, the city's own ecoregion.
    //
    // `city_country` binds each city's `country`, which the summary page's
    // country scope filters on; the (city, ...) summaries re-sum under it.
    //
    // `native_locality_bucket` tests the active city's ecoregion, biome and
    // realm (the `active_city_*` constants) against the species' native range
    // as lists (`species_native_range` in tree_rollup_source), not against one
    // row per native ecoregion: a species native to two ecoregions is one
    // bucket, its best match, so its trees are counted once, and the bucket
    // is a species property the (city, species) summary re-sums.
    contents: `import tree_enrichment;
import tree_info;
import tree_rollup_source;
import ecoregion_info;
import city_ecoregion;
import city_country;
import std.display;

constant active_city <- '${escapedCity}';
constant active_city_ecoregion <- ${context.active_city_ecoregion};
constant active_city_usda_zone <- ${context.active_city_usda_zone};
constant active_city_biome <- '${activeCityBiome}';
constant active_city_realm <- '${activeCityRealm}';

def is_full_sun(x) -> x = 'full_sun';
def is_partial_shade(x) -> x = 'partial_shade';
def is_shade(x) -> x = 'shade';


def is_active_ecoregion(x) -> x = active_city_ecoregion;
def is_active_biome(x) -> x = active_city_biome;
def is_active_realm(x) -> x = active_city_realm;

# One bucket per species, its best match against the active city. A species
# with no recorded range (and every unidentified tree) is Unknown, not foreign:
# falling through to the last bucket counted missing data as the worst case.
property species.native_locality_bucket <- CASE
    WHEN native_ecoregions is null or len(native_ecoregions) = 0 THEN 'Unknown'
    WHEN len(array_filter(native_ecoregions, @is_active_ecoregion)) > 0 THEN 'Native'
    WHEN len(array_filter(native_biomes, @is_active_biome)) > 0 THEN 'Same biome, non-native'
    WHEN len(array_filter(native_realms, @is_active_realm)) > 0 THEN 'Native Region, Different Biome'
  else 'Non-Native, Different Biome'
end::string;

auto hardiness_fit_bucket <- CASE
  when usda_zone_min is null or usda_zone_max is null then 'Unknown'
  when active_city_usda_zone < usda_zone_min or active_city_usda_zone > usda_zone_max then 'Outside zone'
  when active_city_usda_zone = usda_zone_min or active_city_usda_zone = usda_zone_max then 'Edge of tolerance'
  else 'Well within zone'
end::string;

auto water_resilience_bucket <- CASE
  when water_needs = 'high' and drought_tolerance = 'low' then 'High water / low drought tolerance'
  when water_needs = 'low' and drought_tolerance = 'high' then 'Low water / high drought tolerance'
  when water_needs is null or drought_tolerance is null then 'Unknown'
  else 'Moderate / mixed'
end::string;

auto lifespan_bucket <- CASE
  when lifespan_max_years is null and lifespan_min_years is null then 'Unknown'
  when coalesce(lifespan_max_years, lifespan_min_years) < 50 then 'Short-lived (<50y)'
  when coalesce(lifespan_max_years, lifespan_min_years) < 150 then 'Medium-lived (50-149y)'
  else 'Long-lived (150+y)'
end::string;

auto sun_exposure_label <- CASE
  when len(array_filter(sun_exposure, @is_shade)) > 0 then 'Shade'
  when len(array_filter(sun_exposure, @is_partial_shade)) > 0 then 'Partial shade'
  when len(array_filter(sun_exposure, @is_full_sun)) > 0 then 'Full sun'
end::string;

auto dominance_rank <- rank(species) over (order by count(tree_id) by species desc, species asc);

auto cumulative_tree_share_pct <- ((sum count(tree_id) by species order by dominance_rank asc) / (count(tree_id) by *))::float::percent;

`,
  }
}
