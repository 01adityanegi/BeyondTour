/**
 * Beyond Tour — Culture Hub & Living Directory Controller
 * Manages regional festival filtering, Google Maps & Leaflet layer switcher,
 * Nanda Devi Raj Jat trail polylines, peak markers, and modal views.
 */

function initLivingCultureDirectory() {
  if (typeof Alpine === 'undefined') return;

  const festElem = document.getElementById('featured-festivals-data');
  const festivalsList = festElem ? JSON.parse(festElem.textContent || '[]') : [];

  const cultElem = document.getElementById('living-culture-data');
  const livingCultureList = cultElem ? JSON.parse(cultElem.textContent || '[]') : [];

  const yatraElem = document.getElementById('nanda-yatra-data');
  const nandaYatraData = yatraElem ? JSON.parse(yatraElem.textContent || '{}') : {};

  const mapElem = document.getElementById('map-locations-data');
  const mapLocationsList = mapElem ? JSON.parse(mapElem.textContent || '[]') : [];

  const cfgElem = document.getElementById('initial-config-data');
  const cfg = cfgElem ? JSON.parse(cfgElem.textContent || '{}') : {};

  const urlParams = new URLSearchParams(window.location.search);

  Alpine.data('livingCultureDirectory', () => ({
    festivals: festivalsList,
    livingCulture: livingCultureList,
    nandaYatra: nandaYatraData,
    mapLocations: mapLocationsList,

    // Filter states
    region: sessionStorage.getItem('beyond_tour_region') || urlParams.get('region') || cfg.selectedRegion || 'all',
    activeTab: urlParams.get('tab') || 'all',
    selectedSeason: 'all',
    selectedMonth: urlParams.get('month') || cfg.selectedMonth || 'all',
    selectedCategory: urlParams.get('category') || cfg.selectedCategory || 'all',
    happeningSoon: urlParams.get('soon') === '1' || cfg.happeningSoon || false,
    selectedMapPin: null,
    mapFilterMode: 'all',
    searchQuery: cfg.searchQuery || urlParams.get('q') || '',

    // Leaflet Real Map state
    mapInstance: null,
    tileLayers: {},
    activeTileLayerKey: 'street',
    mapMarkers: {},
    trailPolyline: null,
    trailGlow: null,
    peaksGroup: null,

    // 2027 Upcoming Events Calendar state
    upcomingCalYear: 2027,
    upcomingCalMonth: 0, // January 2027
    upcomingSelectedIso: '2027-01-14',
    upcomingQuickMonths: [
      { label: 'Jan', m: 0 },
      { label: 'Feb', m: 1 },
      { label: 'Mar', m: 2 },
      { label: 'Apr', m: 3 },
      { label: 'Jul', m: 6 },
      { label: 'Aug', m: 7 },
      { label: 'Oct', m: 9 },
      { label: 'Nov', m: 10 },
      { label: 'Dec', m: 11 }
    ],

    // Yatra stage selection state
    activeYatraStageNumber: (nandaYatraData.live_yatra_status && nandaYatraData.live_yatra_status.active_stage_number) || 18,
    yatraRulesOpen: false,

    // Modals state
    activeModal: null,
    modalOpen: false,
    calendarModalOpen: false,
    activeArtModal: null,
    activeArtImageIndex: 0,
    artModalOpen: false,

    init() {
      this.$watch('region', (val) => {
        sessionStorage.setItem('beyond_tour_region', val);
        const url = new URL(window.location);
        if (val === 'all') url.searchParams.delete('region');
        else url.searchParams.set('region', val);
        window.history.pushState({}, '', url);
        this.onFilterChange();
      });
      this.$watch('activeTab', () => this.onFilterChange());
      this.$watch('selectedSeason', () => this.onFilterChange());
      this.$watch('selectedMonth', () => this.onFilterChange());
      this.$watch('selectedCategory', () => this.onFilterChange());
      this.$watch('happeningSoon', () => this.onFilterChange());
      this.$watch('selectedMapPin', () => this.onFilterChange());
      this.$watch('searchQuery', () => this.onFilterChange());
      this.$watch('mapFilterMode', () => {
        this.onFilterChange();
        this.updateMarkerVisibility();
      });

      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
        this.initGoogleMap();
      });
    },

    onFilterChange() {
      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
      });
    },

    setRegion(reg) {
      this.region = reg;
    },

    setTab(tab) {
      this.activeTab = tab;
      this.selectedMapPin = null;
    },

    initGoogleMap() {
      if (this.mapInstance || !document.getElementById('uttarakhand-google-map')) return;
      if (typeof L === 'undefined') {
        setTimeout(() => this.initGoogleMap(), 250);
        return;
      }

      // Initialize map centered over Uttarakhand
      const map = L.map('uttarakhand-google-map', {
        center: [30.08, 79.40],
        zoom: 8,
        minZoom: 7,
        maxZoom: 16,
        scrollWheelZoom: false
      });
      this.mapInstance = map;

      // Real Interactive Map Tile Layers (OpenStreetMap, OpenTopoMap, Esri Satellite)
      this.tileLayers = {
        street: L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
          attribution: '&copy; OpenStreetMap contributors',
          maxZoom: 18
        }),
        topo: L.tileLayer('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', {
          attribution: '&copy; OpenTopoMap (CC-BY-SA)',
          maxZoom: 17
        }),
        satellite: L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
          attribution: 'Tiles &copy; Esri',
          maxZoom: 18
        })
      };

      // Fallback to OpenStreetMap if an alternate tile layer fails
      let fallbackApplied = false;
      Object.entries(this.tileLayers).forEach(([key, layer]) => {
        if (key === 'street') return;
        layer.on('tileerror', () => {
          if (!fallbackApplied && this.mapInstance && !this.mapInstance.hasLayer(this.tileLayers.street)) {
            fallbackApplied = true;
            this.tileLayers.street.addTo(this.mapInstance);
          }
        });
      });
      this.tileLayers[this.activeTileLayerKey].addTo(map);

      // High Himalayan Snow Peaks
      const peaks = [
        { name: 'Nanda Devi (7,816m)', lat: 30.3756, lng: 79.9708, tag: 'Highest Peak in Uttarakhand' },
        { name: 'Trishul (7,120m)', lat: 30.3167, lng: 79.7667, tag: 'Sacred Trident of Lord Shiva' },
        { name: 'Chaukhamba (7,138m)', lat: 30.7469, lng: 79.2839, tag: 'Four-Pillared Crest of Garhwal' },
        { name: 'Panchachuli (6,334m)', lat: 30.2194, lng: 80.4283, tag: 'Five Chariots of Pandavas' },
        { name: 'Bandarpunch (6,316m)', lat: 31.1044, lng: 78.5528, tag: 'Sacred Monkey Tail Crest' }
      ];

      this.peaksGroup = L.layerGroup();
      peaks.forEach((peak) => {
        const peakIcon = L.divIcon({
          className: 'custom-peak-pin',
          html: `<div class="peak-marker-label">
                   <span class="text-amber-300">▲</span>
                   <span>${peak.name}</span>
                 </div>`,
          iconSize: [150, 26],
          iconAnchor: [75, 13]
        });
        const m = L.marker([peak.lat, peak.lng], { icon: peakIcon });
        m.bindPopup(`
          <div class="p-3 text-xs">
            <div class="text-[10px] uppercase font-bold text-amber-400 tracking-wider">High Himalayan Crest</div>
            <div class="text-sm font-serif font-bold text-white mt-0.5">${peak.name}</div>
            <div class="text-white/80 text-[11px] mt-1">${peak.tag}</div>
          </div>
        `);
        this.peaksGroup.addLayer(m);
      });
      this.peaksGroup.addTo(map);

      // 280-km Sacred Nanda Devi Raj Jat Yatra Trail
      const trailWaypoints = [
        [30.2520, 79.2310], // Stage 1: Nauti Village
        [30.2300, 79.2800], // Stage 2: Idabhadani
        [30.2100, 79.3100], // Stage 3: Chandpur Garhi
        [30.1500, 79.3900], // Stage 4: Kulsari
        [30.1100, 79.4500], // Stage 5: Chepdyun
        [30.0700, 79.5200], // Stage 6: Nandkeshari (Kumaon/Garhwal union)
        [30.0900, 79.5700], // Stage 7: Faldiya Gaon
        [30.1100, 79.6000], // Stage 8: Mundoli
        [30.1347, 79.6231], // Stage 9: Wan Village
        [30.1700, 79.6500], // Stage 10: Gairoli Patal
        [30.1982, 79.6823], // Stage 11: Bedni Bugyal
        [30.2200, 79.7000], // Stage 12: Pather Nachauni
        [30.2450, 79.7150], // Stage 13: Baguabasa
        [30.2644, 79.7322], // Stage 14: Roopkund
        [30.2720, 79.7450], // Stage 15: Jurangali Pass (4,850m)
        [30.2750, 79.7520], // Stage 16: Shila Samudra
        [30.2770, 79.7570], // Stage 17: Chandaniya Ghat
        [30.2790, 79.7620]  // Stage 18: Homkund (Final Destination)
      ];

      // Outer glow line (subtler since 2026 yatra concluded)
      this.trailGlow = L.polyline(trailWaypoints, {
        color: '#f59e0b',
        weight: 6,
        opacity: 0.2,
        lineCap: 'round',
        lineJoin: 'round'
      }).addTo(map);

      // Main dashed trail
      this.trailPolyline = L.polyline(trailWaypoints, {
        color: '#b45309',
        weight: 3,
        opacity: 0.45,
        dashArray: '6, 8',
        lineCap: 'round',
        lineJoin: 'round'
      }).addTo(map);

      this.trailPolyline.bindPopup(`
        <div class="p-3.5 text-xs max-w-xs">
          <div class="flex items-center gap-1.5 text-amber-400 font-bold uppercase tracking-wider text-[10px]">
            <span>2026 Pilgrimage Concluded · Next: 2038</span>
          </div>
          <div class="text-sm font-serif font-bold text-white mt-1">Shri Nanda Devi Raj Jat Trail (280 km)</div>
          <p class="text-white/85 text-[11px] mt-1.5 leading-relaxed">
            Completed 5–23 Sep 2026 across 18 sacred stages from Nauti village to Homkund Lake.
          </p>
          <div class="mt-3 pt-2 border-t border-white/15 flex items-center justify-between">
            <span class="text-[10px] text-amber-300 font-semibold">18 Completed Stages</span>
            <a href="#nanda-raj-jat-section" class="px-2.5 py-1 rounded-lg bg-amber-500 text-charcoal font-bold text-[10px] hover:bg-amber-400 transition-colors">
              Completed Archive ↓
            </a>
          </div>
        </div>
      `);

      // Create Cultural Markers
      this.createCulturalMarkers();

      // Bridge popup actions to Alpine directory
      window.selectMapLocationFromPopup = (locId) => {
        const found = this.mapLocations.find(l => l.id === locId);
        if (found) {
          this.selectMapPin(found);
          const grid = document.getElementById('festivals-grid');
          if (grid) {
            grid.scrollIntoView({ behavior: 'smooth' });
          }
        }
      };

      setTimeout(() => {
        if (this.mapInstance) this.mapInstance.invalidateSize();
      }, 350);
    },

    switchMapLayer(layerKey) {
      if (!this.mapInstance || !this.tileLayers[layerKey]) return;
      if (this.activeTileLayerKey === layerKey) return;

      this.mapInstance.removeLayer(this.tileLayers[this.activeTileLayerKey]);
      this.tileLayers[layerKey].addTo(this.mapInstance);
      this.activeTileLayerKey = layerKey;
    },

    resetMapView() {
      if (!this.mapInstance) return;
      this.clearMapPin();
      this.mapInstance.flyTo([30.08, 79.40], 8, { duration: 1.2 });
    },

    focusRajJatTrail() {
      if (!this.mapInstance || !this.trailPolyline) return;
      this.mapInstance.fitBounds(this.trailPolyline.getBounds().pad(0.25), {
        duration: 1.4,
        maxZoom: 11
      });
      setTimeout(() => {
        if (this.trailPolyline) this.trailPolyline.openPopup();
      }, 600);
    },

    createCulturalMarkers() {
      if (!this.mapInstance) return;

      Object.values(this.mapMarkers).forEach(m => this.mapInstance.removeLayer(m));
      this.mapMarkers = {};

      this.mapLocations.forEach((loc) => {
        if (!loc.lat || !loc.lng) return;

        const isGarhwal = (loc.division || loc.region || '').toLowerCase().includes('garhwal');
        const isYatra = loc.id === 'nauti' || loc.id === 'wan-village' || loc.id === 'homkund';

        const bgClass = isYatra 
          ? 'bg-stone-800/95 text-amber-200 border-amber-400/50' 
          : (isGarhwal 
              ? 'bg-[#16302b] text-[#f7f3ec] border-[#6b8f71]' 
              : 'bg-[#c1622d] text-white border-amber-200');

        const iconHtml = `
          <div class="relative cursor-pointer transition-transform duration-200 hover:scale-110">
            <div class="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold shadow-lg border ${bgClass} whitespace-nowrap">
              <span class="w-2 h-2 rounded-full ${isYatra ? 'bg-amber-300' : 'bg-white/80'}"></span>
              <span>${loc.name}</span>
            </div>
          </div>
        `;

        const customIcon = L.divIcon({
          className: 'culture-map-pin',
          html: iconHtml,
          iconSize: [120, 28],
          iconAnchor: [60, 14]
        });

        const marker = L.marker([loc.lat, loc.lng], { icon: customIcon });

        const festivalsListHtml = (loc.festivals && loc.festivals.length) 
          ? `<div class="text-[11px] text-white/90 mt-1.5"><span class="text-amber-300 font-semibold">Festivals:</span> ${loc.festivals.join(', ')}</div>` 
          : '';
        const craftsListHtml = (loc.crafts && loc.crafts.length) 
          ? `<div class="text-[11px] text-white/90 mt-0.5"><span class="text-emerald-300 font-semibold">Crafts:</span> ${loc.crafts.join(', ')}</div>` 
          : '';

        marker.bindPopup(`
          <div class="p-3.5 text-xs max-w-xs">
            <div class="flex items-center justify-between gap-2">
              <span class="text-[10px] uppercase font-bold tracking-wider ${isGarhwal ? 'text-emerald-300' : 'text-amber-300'}">
                ${loc.division || loc.region} Division
              </span>
              <span class="px-1.5 py-0.5 rounded bg-white/10 text-[9px] text-white capitalize">${loc.type}</span>
            </div>
            <div class="text-sm font-serif font-bold text-white mt-1">${loc.name}</div>
            <p class="text-white/80 text-[11px] mt-1 leading-relaxed">${loc.description || ''}</p>
            ${festivalsListHtml}
            ${craftsListHtml}
            <div class="mt-3 pt-2.5 border-t border-white/15 flex items-center justify-between gap-2">
              <button type="button"
                      onclick="window.selectMapLocationFromPopup('${loc.id}')"
                      class="px-3 py-1 rounded-lg bg-terracotta text-white font-bold text-[11px] hover:bg-terracotta-hover transition-colors shadow-xs">
                Filter Festivals Below ↓
              </button>
              ${isYatra ? `<a href="#nanda-raj-jat-section" class="text-[10px] text-amber-300 underline font-medium">Completed Archive ↓</a>` : ''}
            </div>
          </div>
        `);

        marker.on('click', () => {
          this.selectMapPin(loc);
        });

        this.mapMarkers[loc.id] = marker;
        marker.addTo(this.mapInstance);
      });
    },

    updateMarkerVisibility() {
      if (!this.mapInstance) return;
      const filtered = this.filteredMapLocations;
      const filteredIds = new Set(filtered.map(l => l.id));

      // Toggle Raj Jat trail visibility & opacity based on mapFilterMode
      if (this.trailPolyline && this.trailGlow) {
        if (this.mapFilterMode === 'festivals') {
          this.trailPolyline.setStyle({ opacity: 0 });
          this.trailGlow.setStyle({ opacity: 0 });
        } else if (this.mapFilterMode === 'pilgrimage') {
          this.trailPolyline.setStyle({ opacity: 0.95 });
          this.trailGlow.setStyle({ opacity: 0.45 });
        } else {
          this.trailPolyline.setStyle({ opacity: 0.45 });
          this.trailGlow.setStyle({ opacity: 0.2 });
        }
      }

      Object.entries(this.mapMarkers).forEach(([id, marker]) => {
        if (filteredIds.has(id)) {
          if (!this.mapInstance.hasLayer(marker)) {
            marker.addTo(this.mapInstance);
          }
        } else {
          if (this.mapInstance.hasLayer(marker)) {
            this.mapInstance.removeLayer(marker);
          }
        }
      });
    },

    selectMapPin(pin) {
      if (this.selectedMapPin === pin.id) {
        this.selectedMapPin = null;
      } else {
        this.selectedMapPin = pin.id;
        if (pin.region && this.activeTab !== 'all' && this.activeTab !== pin.region.toLowerCase()) {
          this.activeTab = 'all';
        }
        if (this.mapInstance && pin.lat && pin.lng) {
          this.mapInstance.flyTo([pin.lat, pin.lng], 11, { duration: 1.2 });
          const m = this.mapMarkers[pin.id];
          if (m) {
            setTimeout(() => m.openPopup(), 450);
          }
        }
      }
    },

    clearMapPin() {
      this.selectedMapPin = null;
      if (this.mapInstance) {
        this.mapInstance.closePopup();
        this.mapInstance.flyTo([30.08, 79.40], 8, { duration: 1.2 });
      }
    },

    clearAllFilters() {
      this.activeTab = 'all';
      this.region = 'all';
      sessionStorage.setItem('beyond_tour_region', 'all');
      this.selectedSeason = 'all';
      this.selectedMonth = 'all';
      this.selectedCategory = 'all';
      this.happeningSoon = false;
      this.selectedMapPin = null;
      this.searchQuery = '';
      this.mapFilterMode = 'all';
      const url = new URL(window.location);
      url.searchParams.delete('region');
      url.searchParams.delete('month');
      url.searchParams.delete('category');
      url.searchParams.delete('soon');
      url.searchParams.delete('q');
      window.history.pushState({}, '', url);
      if (this.mapInstance) {
        this.mapInstance.closePopup();
        this.mapInstance.flyTo([30.08, 79.40], 8, { duration: 1.2 });
      }
    },

    openModal(fest) {
      this.activeModal = fest;
      this.modalOpen = true;
      document.body.style.overflow = 'hidden';
      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
      });
    },

    closeModal() {
      this.modalOpen = false;
      this.activeModal = null;
      document.body.style.overflow = '';
    },

    openArtModal(art) {
      this.activeArtModal = art;
      this.activeArtImageIndex = 0;
      this.artModalOpen = true;
      document.body.style.overflow = 'hidden';
      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
      });
    },

    closeArtModal() {
      this.artModalOpen = false;
      this.activeArtModal = null;
      document.body.style.overflow = '';
    },

    openCalendarModal() {
      this.calendarModalOpen = true;
      document.body.style.overflow = 'hidden';
      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
      });
    },

    closeCalendarModal() {
      this.calendarModalOpen = false;
      document.body.style.overflow = '';
    },

    get filteredFestivals() {
      const q = this.searchQuery.toLowerCase().trim();
      const tab = this.activeTab.toLowerCase();
      const season = this.selectedSeason.toLowerCase();
      const pinId = this.selectedMapPin;
      const reg = (this.region || 'all').toLowerCase();
      const monthFilter = (this.selectedMonth || 'all').toLowerCase();
      const catFilter = (this.selectedCategory || 'all').toLowerCase();

      return this.festivals.filter((f) => {
        // Region filter (shared state)
        if (reg !== 'all') {
          const fReg = (f.region || '').toLowerCase();
          if (!fReg.includes(reg)) return false;
        }

        // Tab filter
        if (tab === 'kumaon' && f.region !== 'kumaon') return false;
        if (tab === 'garhwal' && f.region !== 'garhwal') return false;
        if (tab === 'festivals' && f.type_key !== 'festivals' && !f.category.toLowerCase().includes('festival')) return false;
        if (tab === 'fairs' && f.type_key !== 'fairs' && !f.category.toLowerCase().includes('fair')) return false;
        if (tab === 'folk_culture' && f.type_key !== 'folk_culture' && !f.category.toLowerCase().includes('folk') && !f.category.toLowerCase().includes('tradition')) return false;
        if (tab === 'seasonal' && f.type_key !== 'seasonal' && !f.category.toLowerCase().includes('seasonal') && !f.category.toLowerCase().includes('harvest')) return false;

        // Month filter (AND logic)
        if (monthFilter !== 'all') {
          const mText = ((f.month || '') + ' ' + (f.when_celebrated || '') + ' ' + (f.date_display || '')).toLowerCase();
          if (!mText.includes(monthFilter)) return false;
        }

        // Category filter (AND logic)
        if (catFilter !== 'all') {
          const cText = (f.category || '').toLowerCase();
          if (!cText.includes(catFilter)) return false;
        }

        // Happening soon toggle (date-range logic)
        if (this.happeningSoon) {
          const nowMonth = new Date().toLocaleString('en-US', { month: 'long' }).toLowerCase();
          const dText = ((f.date_display || '') + ' ' + (f.when_celebrated || '') + ' ' + (f.month || '')).toLowerCase();
          const isSoon = Boolean(f.is_happening_soon || dText.includes(nowMonth));
          if (!isSoon) return false;
        }

        // Season filter
        if (season !== 'all') {
          const fSeason = (f.season || '').toLowerCase();
          if (!fSeason.includes(season)) return false;
        }

        // Map pin filter
        if (pinId) {
          const mKey = (f.map_location_key || '').toLowerCase();
          const dist = (f.district || '').toLowerCase();
          const loc = (f.location || '').toLowerCase();
          if (mKey !== pinId && !dist.includes(pinId) && !loc.includes(pinId)) {
            return false;
          }
        }

        // Search query
        if (q) {
          const searchFields = [
            f.title,
            f.subtitle,
            f.district,
            f.location,
            f.category,
            f.short_story,
            f.cultural_significance,
            ...(f.visitor_experience || [])
          ].filter(Boolean).join(' ').toLowerCase();

          if (!searchFields.includes(q)) return false;
        }

        return true;
      });
    },

    get upcomingFestivals() {
      return this.filteredFestivals.filter(f => (f.event_status || 'upcoming') !== 'previous');
    },

    get upcomingEventsByDate() {
      const byDate = {};
      const monthNames = {
        january: 1, jan: 1, february: 2, feb: 2, march: 3, mar: 3,
        april: 4, apr: 4, may: 5, june: 6, jun: 6, july: 7, jul: 7,
        august: 8, aug: 8, september: 9, sep: 9, sept: 9,
        october: 10, oct: 10, november: 11, nov: 11, december: 12, dec: 12
      };
      const addEvent = (iso, fest) => {
        if (!byDate[iso]) byDate[iso] = [];
        if (!byDate[iso].some(x => x.id === fest.id)) byDate[iso].push(fest);
      };

      this.upcomingFestivals.forEach((fest) => {
        const raw = `${fest.event_date || ''} ${fest.date_display || ''} ${fest.when_celebrated || ''}`;
        // Match ISO format YYYY-MM-DD
        const isoMatch = raw.match(/(202[6-9])-(\d{2})-(\d{2})/);
        if (isoMatch) {
          addEvent(`${isoMatch[1]}-${isoMatch[2]}-${isoMatch[3]}`, fest);
          return;
        }
        // Match range like "15 – 22 January 2027" or "1 – 7 March"
        const rangeMatch = raw.match(/(\d{1,2})\s*[–\-to]+\s*(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s*(202[6-9])?/i);
        if (rangeMatch) {
          const d1 = parseInt(rangeMatch[1], 10);
          const d2 = parseInt(rangeMatch[2], 10);
          const m = monthNames[rangeMatch[3].toLowerCase()];
          const yr = rangeMatch[4] ? parseInt(rangeMatch[4], 10) : 2027;
          if (yr === 2027 && m) {
            for (let d = d1; d <= Math.min(d2, 31); d++) {
              addEvent(`2027-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`, fest);
            }
            return;
          }
          if (yr === 2026) return;
        }
        // Match single date like "16 July 2027" or "14 March" or "March 14"
        const singleMatch = raw.match(/(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s*(202[6-9])?/i)
          || raw.match(/(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(202[6-9]))?/i);
        if (singleMatch) {
          const isMonthFirst = isNaN(parseInt(singleMatch[1], 10));
          const day = parseInt(isMonthFirst ? singleMatch[2] : singleMatch[1], 10);
          const mStr = (isMonthFirst ? singleMatch[1] : singleMatch[2]).toLowerCase();
          const m = monthNames[mStr];
          const yr = singleMatch[3] ? parseInt(singleMatch[3], 10) : 2027;
          if (yr === 2027 && m && day >= 1 && day <= 31) {
            addEvent(`2027-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`, fest);
            return;
          }
          if (yr === 2026) return;
        }
        // Fallback: if guide/business/homestay added a festival with only a month, place it on the 1st of that month in 2027
        const fallbackMonth = fest.month_number || monthNames[(fest.month_name || fest.season_name || '').toLowerCase()];
        if (fallbackMonth) {
          addEvent(`2027-${String(fallbackMonth).padStart(2, '0')}-01`, fest);
        }
      });
      return byDate;
    },

    upcomingMonthLabel() {
      return new Date(this.upcomingCalYear, this.upcomingCalMonth, 1).toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
    },

    prevUpcomingMonth() {
      if (this.upcomingCalMonth > 0) this.upcomingCalMonth--;
    },

    nextUpcomingMonth() {
      if (this.upcomingCalMonth < 11) this.upcomingCalMonth++;
    },

    upcomingCalendarCells() {
      const first = new Date(this.upcomingCalYear, this.upcomingCalMonth, 1).getDay();
      const total = new Date(this.upcomingCalYear, this.upcomingCalMonth + 1, 0).getDate();
      const byDate = this.upcomingEventsByDate;
      const out = [];
      for (let i = 0; i < first; i++) out.push({ empty: true, events: [] });
      for (let d = 1; d <= total; d++) {
        const iso = `${this.upcomingCalYear}-${String(this.upcomingCalMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        out.push({ empty: false, day: d, iso, events: byDate[iso] || [] });
      }
      return out;
    },

    selectedUpcomingCalendarEvents() {
      return this.upcomingEventsByDate[this.upcomingSelectedIso] || [];
    },

    get previousFestivals() {
      return this.filteredFestivals.filter(f => f.event_status === 'previous');
    },

    get activeYatraStage() {
      if (!this.nandaYatra || !this.nandaYatra.stages) return null;
      return this.nandaYatra.stages.find(s => s.number === this.activeYatraStageNumber) || this.nandaYatra.stages[0];
    },

    setYatraStage(num) {
      this.activeYatraStageNumber = num;
      this.$nextTick(() => {
        if (window.lucide) lucide.createIcons();
      });
    },

    get filteredMapLocations() {
      if (this.mapFilterMode === 'festivals') {
        return this.mapLocations.filter(l => l.type === 'festival' || l.type === 'both');
      }
      if (this.mapFilterMode === 'pilgrimage') {
        return this.mapLocations.filter(l => l.id === 'nauti' || l.id === 'wan-village' || l.id === 'homkund' || (l.festivals && l.festivals.some(f => f.toLowerCase().includes('yatra') || f.toLowerCase().includes('raj jat'))));
      }
      return this.mapLocations;
    },

    get activePinObject() {
      if (!this.selectedMapPin) return null;
      return this.mapLocations.find(l => l.id === this.selectedMapPin) || null;
    }
  }));
}

if (window.Alpine) {
  initLivingCultureDirectory();
} else {
  document.addEventListener('alpine:init', initLivingCultureDirectory);
}
