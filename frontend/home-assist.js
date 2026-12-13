'use strict';

const app = document.querySelector('#app');
const ASSET = '/assets/';
const SHORTCUTS = [
  { serviceId: 'plumber', label: 'Leaking tap', image: 'tap.svg', description: 'Water is leaking from a tap or below the sink.' },
  { serviceId: 'pest', label: 'Cockroaches', image: 'pest.svg', description: 'I have cockroaches at home.' },
  { serviceId: 'ac_repair', label: 'AC not cooling', image: 'ac.svg', description: 'My AC is running but not cooling.' },
];
const SCREEN = Object.freeze({
  COMPLETED_BOOKING: 'COMPLETED_BOOKING', INPUT: 'INPUT', ANALYSING: 'ANALYSING',
  OPTIONAL_CLARIFICATION: 'OPTIONAL_CLARIFICATION', RECOMMENDATION: 'RECOMMENDATION',
  SERVICE_SELECTION: 'SERVICE_SELECTION', REVIEW: 'REVIEW',
});
const state = {
  screen: SCREEN.COMPLETED_BOOKING,
  photo: null,
  description: '',
  clarification: null,
  recommendedServiceId: null,
  selectedServiceOptions: [],
  selectedServiceOption: 0,
  error: '',
  loading: false,
  result: null,
  catalogue: [],
  recipient: false,
  fromRecipient: false,
  clarificationCount: 0,
};
let activeCameraStream = null;
let cameraDialog = null;

const icons = {
  home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/></svg>',
  bookings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M8 9h8M8 13h8M8 17h5"/></svg>',
  profile: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.5"/><path d="M5 21a7 7 0 0 1 14 0"/></svg>',
  camera: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h3l1.4-2h7.2L17 7h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="3.3"/></svg>',
  back: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="m14.5 5-7 7 7 7M8 12h12"/></svg>',
  reset: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11a9 9 0 1 1 2.6 6.4M3 4v7h7"/></svg>',
  close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="m6 6 12 12M18 6 6 18"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4 4L19 6"/></svg>',
  photo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9" r="1.5"/><path d="m21 15-5-5L5 20"/></svg>',
};
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
const byId = (id) => state.catalogue.find((item) => item.id === id);
const icon = (name) => icons[name] || '';
const selectedService = () => byId(state.recommendedServiceId);

function header({ back = false } = {}) {
  return `<header class="topbar">
    <div class="brand"><span class="brand-mark" aria-hidden="true">UC</span><div><div class="brand-name">Urban Company</div><div class="brand-city">Home services · Bengaluru</div></div></div>
    <div class="header-actions">${back ? `<button class="icon-button" data-action="back" aria-label="Go back">${icon('back')}</button>` : ''}<button class="icon-button" data-action="reset" aria-label="Start over" title="Start over">${icon('reset')}</button></div>
  </header>`;
}

function nav(active = 'home') {
  return `<nav class="bottomnav" aria-label="Main navigation">
    <button class="nav-item ${active === 'home' ? 'active' : ''}" data-action="home" ${active === 'home' ? 'aria-current="page"' : ''}>${icon('home')}<span>Home</span></button>
    <button class="nav-item ${active === 'bookings' ? 'active' : ''}" data-action="bookings" ${active === 'bookings' ? 'aria-current="page"' : ''}>${icon('bookings')}<span>Bookings</span></button>
    <button class="nav-item ${active === 'profile' ? 'active' : ''}" data-action="profile" ${active === 'profile' ? 'aria-current="page"' : ''}>${icon('profile')}<span>Profile</span></button>
  </nav>`;
}

function shell(content, active = 'home', back = false) {
  state.recipient = false;
  app.innerHTML = header({ back }) + `<section class="content">${content}</section>` + nav(active);
  app.setAttribute('aria-busy', state.loading ? 'true' : 'false');
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function serviceImage(service) {
  if (!service) return ASSET + 'deep-clean.svg';
  if (['plumber', 'geyser', 'geyser_service', 'tap_repair', 'wash_basin_leakage', 'plumber_consultation'].includes(service.id)) return ASSET + 'tap.svg';
  if (service.id.startsWith('fan_')) return ASSET + 'fan.svg';
  if (service.id === 'electrician' || service.id === 'switch_replace') return ASSET + 'switch.svg';
  if (service.id === 'pest') return ASSET + 'pest.svg';
  if (service.id === 'sofa') return ASSET + 'sofa.svg';
  if (service.id.startsWith('ac_') || service.id === 'fan_cleaning') return ASSET + 'ac.svg';
  if (service.id === 'bathroom' || service.id === 'kitchen') return ASSET + 'deep-clean.svg';
  return ASSET + 'deep-clean.svg';
}

function image(source, alt, className = '') {
  const fallback = ASSET + 'deep-clean.svg';
  return `<img class="${className}" src="${esc(source)}" alt="${esc(alt)}" loading="eager" onerror="if(!this.dataset.fallback){this.dataset.fallback='1';this.src='${fallback}'}">`;
}

function completedBooking() {
  state.screen = SCREEN.COMPLETED_BOOKING;
  const shortcuts = SHORTCUTS.map((item) => `<button class="shortcut" data-shortcut="${esc(item.serviceId)}" aria-label="Find service: ${esc(item.label)}">${image(ASSET + item.image, '')}<span>${esc(item.label)}</span></button>`).join('');
  shell(`<div class="success-pill">${icon('check')} Booking completed</div>
    <h1 class="title">What else needs fixing in this flat?</h1>
    <article class="booking">${image(ASSET + 'deep-clean.svg', 'Home after a deep cleaning')}<div class="booking-copy"><div class="booking-state">${icon('check')} Completed today</div><p class="booking-title">Full home deep cleaning</p><p class="booking-meta">Bengaluru · Demo booking</p></div></article>
    <button class="primary-photo" data-action="open-input"><span class="camera-tile">${icon('camera')}</span><span><strong>Take or upload a photo</strong><small>Show us what needs fixing</small></span></button>
    <label class="field-label" for="home-description">Or describe it in a few words</label>
    <input id="home-description" class="text-input" type="text" maxlength="1200" placeholder="E.g. the kitchen tap is leaking" autocomplete="off">
    <button class="button button-primary full-width" data-action="text-find">Find a service</button>
    <h2 class="section-title">Common flat issues</h2><div class="shortcuts">${shortcuts}</div>`);
}

function photoInputs() {
  return '<input id="file-picker" type="file" accept="image/jpeg,image/png,image/webp" hidden>';
}

function errorBlock() {
  return state.error ? `<p class="error" role="alert">${esc(state.error)}</p>` : '';
}

function inputScreen({ back = true } = {}) {
  state.screen = SCREEN.INPUT;
  const preview = state.photo
    ? `<div class="photo-frame">${image(state.photo.dataUrl, 'Your selected household photo')}<button class="photo-remove" data-action="remove-photo" aria-label="Remove photo">${icon('close')}</button></div>`
    : `<div class="photo-frame"><div class="photo-placeholder">${icon('photo')}<p>Your photo will appear here</p></div></div>`;
  const action = state.photo || state.description.trim()
    ? `<button class="button button-primary full-width" data-action="find">Find matching service</button>`
    : `<button class="button button-primary full-width" data-action="find" disabled>Find matching service</button>`;
  shell(`<div class="eyebrow">HOME SERVICES</div><h1 class="title">Show us what needs fixing</h1><p class="subtitle">Add a photo or describe the problem. Photos are used for service matching and are not added to a share link.</p>
    ${preview}<div class="photo-actions"><button class="button button-secondary" data-action="camera">${icon('camera')} Use camera</button><button class="button button-secondary" data-action="upload">${icon('photo')} Upload photo</button></div>
    ${photoInputs()}<label class="field-label" for="need-description">Add a detail <span class="small">(optional)</span></label><textarea id="need-description" class="text-input" maxlength="500" placeholder="For example, the AC is running but not cooling">${esc(state.description)}</textarea>
    <p class="small">JPEG, PNG or WebP · Up to 15 MB before compression</p>${action}${errorBlock()}<div id="input-feedback" class="feedback"></div>`, 'home', back);
}

function analysingScreen() {
  state.screen = SCREEN.ANALYSING;
  shell(`<div class="eyebrow">HOME SERVICES</div><h1 class="title">Finding the right service</h1>${state.photo ? image(state.photo.dataUrl, 'Photo being analysed', 'issue-preview') : ''}
    ${state.loading ? `<div class="loading-line" role="status"><span class="spinner" aria-hidden="true"></span><span>Checking the issue and service catalogue…</span></div>` : ''}
    ${errorBlock()}<button class="button button-primary full-width" data-action="retry">Retry analysis</button><button class="button button-secondary full-width" data-action="edit">Edit details</button>`, 'home', true);
}

function clarificationScreen() {
  state.screen = SCREEN.OPTIONAL_CLARIFICATION;
  const options = state.clarification?.options || clarificationOptionsForType('other');
  const imagePreview = state.photo ? image(state.photo.dataUrl, 'Your selected household photo', 'issue-preview') : '';
  const cards = options.map((option, index) => `<button class="option ${index === state.clarification.selectedIndex ? 'selected' : ''}" data-clarification="${index}" aria-pressed="${index === state.clarification.selectedIndex}"><span class="radio"></span><span><strong>${esc(option.label)}</strong><small>${esc(option.detail)}</small></span></button>`).join('');
  shell(`${imagePreview}<div class="eyebrow">ONE QUICK QUESTION</div><h1 class="title">${esc(state.clarification?.question || 'Which option best describes it?')}</h1>
    <div class="options">${cards}</div><label class="field-label" for="clarification-detail">Add a detail <span class="small">(optional)</span></label><input id="clarification-detail" class="text-input" type="text" maxlength="300" placeholder="Add anything that will help" value="${esc(state.clarification?.detail || '')}">
    <button class="button button-primary full-width" data-action="continue-clarification">Continue</button>${errorBlock()}`, 'home', true);
}

function priceText(service) {
  if (service.starting_price_inr == null) return 'Price requires confirmation';
  return `₹${Number(service.starting_price_inr).toLocaleString('en-IN')}`;
}

function textList(items) {
  if (!Array.isArray(items) || items.length === 0) return '<p class="small">No separate items are listed.</p>';
  return `<ul>${items.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>`;
}

function serviceCard(service, recipient = false) {
  const priceLabel = service.starting_price_inr == null ? 'Listed price' : 'Listed starting price';
  const inspection = service.inspection_charge || 'No separate inspection charge is listed.';
  const extra = service.possible_extras || 'No additional charges are listed in this record.';
  const inspectionNotes = service.inspection_required || 'No inspection requirement is listed.';
  return `<article class="card">${image(serviceImage(service), service.name, 'card-image')}<div class="card-body">
    <div class="eyebrow">Bengaluru home service</div><h2>${esc(service.name)}</h2>
    <div class="price-row"><span class="price">${esc(priceText(service))}</span><span class="price-note">${priceLabel}</span></div>
    <section class="scope"><h3>Included work</h3>${textList(service.inclusions)}</section>
    <section class="scope"><h3>Not included</h3>${textList(service.exclusions)}</section>
    <section class="scope"><h3>Inspection and unknown costs</h3><p>${esc(inspection)} ${esc(inspectionNotes)}</p></section>
    <section class="scope"><h3>Possible additional charges</h3><p>${esc(extra)}</p></section>
    <details class="disclosure"><summary>Pricing details</summary><p class="small">${esc(service.city)} · checked ${esc(service.verified_on)}</p><a href="${esc(service.source_url)}" target="_blank" rel="noopener noreferrer">Source listing</a></details>
    <button class="button button-primary full-width" data-action="${recipient ? 'details' : 'select-service'}">${recipient ? 'View service details' : 'Continue to booking'}</button>
  </div></article>`;
}

function statusMessage() {
  const result = state.result || {};
  if (result.status === 'safety') return `<section class="notice" role="alert"><strong>Keep everyone safe first</strong><p>${esc(result.summary || 'Move away from the hazard and contact local emergency services or your utility provider from a safe place.')}</p></section><button class="button button-secondary full-width" data-action="another">Check another need</button>`;
  if (result.status === 'clarify-limit') return `<section class="scope"><h2>I couldn’t confirm the right service yet</h2><p>Try another photo or describe the problem in a few more words. I won’t show a service card until there is a clear catalogue match.</p></section><button class="button button-primary full-width" data-action="another">Try another description</button>`;
  if (result.status === 'unsupported') return `<section class="scope"><h2>That service is not in this Bengaluru catalogue</h2><p>Try describing a different household need. I will only show a service when there is a matching listing.</p></section><button class="button button-primary full-width" data-action="another">Try another need</button>`;
  if (result.status === 'no_service') return `<section class="scope"><h2>No professional service appears necessary</h2><p>${esc(result.summary || 'You may be able to handle this without a service visit.')}</p></section><button class="button button-primary full-width" data-action="another">Check another need</button>`;
  if (result.status === 'unrecognizable') return `<section class="scope"><h2>I couldn’t identify the issue from this photo</h2><p>Try a clearer picture or add a short description of what is happening.</p></section><figure class="unclear-example"><img src="${ASSET}leaking-tap-example.jpg" alt="Example photo of a leaking tap"><figcaption>Example photo · leaking tap</figcaption></figure><button class="button button-primary full-width" data-action="use-tap-example">My issue is a leaking tap</button><button class="button button-secondary full-width" data-action="retry">Try my photo again</button><button class="button button-secondary full-width" data-action="edit">Add a description</button>`;
  if (state.error) return `${errorBlock()}<button class="button button-primary full-width" data-action="retry">Retry</button><button class="button button-secondary full-width" data-action="edit">Edit details</button>`;
  return `<section class="scope"><h2>No service card to show</h2><p>The catalogue did not return a verified match.</p></section><button class="button button-primary full-width" data-action="another">Try another need</button>`;
}

function whatsappText(service, recipient, serviceUrl) {
  const roles = {
    owner: 'the flat owner',
    flatmates: 'my flatmates',
    building: 'our building group',
  };
  const cost = service.starting_price_inr == null ? 'Listed price requires confirmation.' : `Listed starting price: ₹${Number(service.starting_price_inr).toLocaleString('en-IN')}.`;
  return `A home service suggestion for ${roles[recipient]}. ${service.name}. ${cost} See what is included and possible extras: ${serviceUrl} Independent product concept; no booking has been made.`;
}

function shareLinks(service) {
  const url = new URL('/prototype', location.origin);
  url.searchParams.set('services', service.id);
  url.searchParams.set('v', state.catalogueVersion || '');
  url.searchParams.set('recipient', '1');
  const shareRoles = [['owner', 'Send to owner'], ['flatmates', 'Send to flatmates'], ['building', 'Send to building group']];
  return `<section class="share-area"><h2>Share this recommendation</h2><div class="share-buttons">${shareRoles.map(([role, label]) => {
    const href = `https://wa.me/?text=${encodeURIComponent(whatsappText(service, role, url.href))}`;
    return `<a class="share-link" data-share-role="${role}" data-service-id="${esc(service.id)}" data-service-url="${esc(url.href)}" href="${esc(href)}" target="_blank" rel="noopener noreferrer"><span>${label}</span><span>WhatsApp</span></a>`;
  }).join('')}</div><button class="button button-secondary full-width" data-action="copy-share" data-service="${esc(service.id)}">Copy recommendation link</button></section>`;
}

function recommendationScreen() {
  state.screen = SCREEN.RECOMMENDATION;
  const result = state.result || {};
  const service = selectedService();
  if (!service) {
    shell(`<div class="eyebrow">HOME SERVICES</div><h1 class="title">${result.status === 'safety' ? 'A safety issue needs attention' : 'Let’s try that again'}</h1>${statusMessage()}`, 'home', false);
    return;
  }
  shell(`<div class="eyebrow">SERVICE MATCH</div><h1 class="title">Here’s the service that fits</h1><p class="subtitle">Service details and charges come from the Bengaluru catalogue.</p>
    ${serviceCard(service)}${shareLinks(service)}<button class="button button-quiet full-width" data-action="another">Ask about another need</button>`, 'home', false);
}

function optionList(service) {
  // Do not invent packages. Catalogue inclusions describe scope, not selectable SKUs.
  // A single native selection row represents the verified service record.
  return [{ label: service.name, detail: service.inclusions?.join(' · ') || 'See the verified service scope below.' }];
}

function serviceSelectionScreen() {
  state.screen = SCREEN.SERVICE_SELECTION;
  const service = selectedService();
  if (!service) return recommendationScreen();
  const options = state.selectedServiceOptions.length ? state.selectedServiceOptions : optionList(service);
  const selectedOption = options[state.selectedServiceOption] || options[0];
  shell(`<div class="eyebrow">SERVICE OPTIONS</div><h1 class="title">Choose this service</h1><p class="subtitle">Review the listed scope and known charges before the simulated booking step.</p>
    ${image(serviceImage(service), service.name, 'issue-preview')}<div class="options service-options">${options.map((option, index) => `<button class="option ${index === state.selectedServiceOption ? 'selected' : ''}" data-service-option="${index}" aria-pressed="${index === state.selectedServiceOption}"><span class="radio"></span><span><strong>${esc(option.label)}</strong><small>${esc(option.detail)}</small></span></button>`).join('')}</div>
    <div class="total"><div class="total-row"><span>Listed starting price</span><strong>${esc(priceText(service))}</strong></div><div class="total-row"><span>Inspection charge</span><span>${esc(service.inspection_charge || 'Not listed')}</span></div><div class="total-row"><span>Possible extras</span><span>${esc(service.possible_extras || 'None listed')}</span></div></div>
    <details class="disclosure"><summary>Pricing details</summary><p class="small">${esc(service.city)} · checked ${esc(service.verified_on)}</p><a href="${esc(service.source_url)}" target="_blank" rel="noopener noreferrer">Source listing</a></details>
    <button class="button button-primary full-width" data-action="review">Review charges</button><button class="button button-secondary full-width" data-action="back-to-recommendation">Back to service</button>`, 'home', true);
}

function reviewScreen() {
  state.screen = SCREEN.REVIEW;
  const service = selectedService();
  if (!service) return recommendationScreen();
  shell(`<div class="eyebrow">REVIEW</div><h1 class="title">Review service and charges</h1><section class="scope"><h2>${esc(service.name)}</h2><p>${esc(optionList(service)[0].detail)}</p></section>
    <div class="total"><div class="total-row"><span>Listed starting price</span><strong>${esc(priceText(service))}</strong></div><div class="total-row"><span>Inspection charge</span><span>${esc(service.inspection_charge || 'Not listed')}</span></div><div class="total-row"><span>Possible additional charges</span><span>${esc(service.possible_extras || 'None listed')}</span></div></div>
    <div class="notice simulated">This is the final simulated step. No booking, payment or professional visit will be created.</div><button class="button button-primary full-width" data-action="simulate">Continue to simulated booking</button><button class="button button-secondary full-width" data-action="back-to-options">Back to service options</button>`, 'bookings', true);
}

function simulatedFinish() {
  const service = selectedService();
  state.screen = SCREEN.REVIEW;
  shell(`<div class="success-pill">${icon('check')} Simulation only</div><h1 class="title">You’re ready for the booking step</h1><p class="subtitle">The prototype stops here. Nothing was booked or charged.</p><section class="scope"><h2>${esc(service?.name || 'Selected service')}</h2><p>${esc(service ? priceText(service) : '')}</p></section><div class="notice simulated">No booking, payment or visit has been created.</div><button class="button button-primary full-width" data-action="reset">Return to Home Assist</button>`, 'bookings', true);
}

function recipientPage(service) {
  state.recipient = true;
  state.screen = SCREEN.RECOMMENDATION;
  const url = new URL(location.href);
  // The share payload has a catalogue ID only. Never retain or echo photo or description.
  app.innerHTML = `<div class="recipient"><div class="brand recipient-brand"><span class="brand-mark" aria-hidden="true">UC</span><div><div class="brand-name">Urban Company</div><div class="brand-city">A service recommendation</div></div></div><div class="eyebrow">BENGALURU HOME SERVICE</div><h1 class="title">${esc(service.name)}</h1><p class="subtitle">A household service recommendation shared with you.</p>${serviceCard(service, true)}<p class="recipient-footer">Independent product concept · No booking has been made</p></div>`;
  app.setAttribute('aria-busy', 'false');
  document.title = `${service.name} · Home Assist`;
}

async function api(endpoint, payload) {
  let response;
  try {
    response = await fetch(`/api/home-assist/${endpoint}`, {
      method: payload ? 'POST' : 'GET',
      headers: payload ? { 'Content-Type': 'application/json' } : {},
      body: payload ? JSON.stringify(payload) : undefined,
      credentials: 'same-origin',
    });
  } catch (error) {
    if (error instanceof TypeError) throw new Error('network_failure');
    throw error;
  }
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) {
    const detail = data.detail || 'analysis_failed';
    if (response.status === 413 || detail === 'photo_too_large') throw new Error('photo_too_large');
    if (response.status === 415 || detail === 'unsupported_image_format') throw new Error('unsupported_image_format');
    if (response.status === 429 && String(detail).includes('quota')) throw new Error('photo_quota_exhausted');
    if (response.status === 422 && detail === 'photo_unrecognizable') throw new Error('photo_unrecognizable');
    if (detail === 'photo_provider_unavailable' || detail === 'photo_analysis_failed') throw new Error(detail);
    if (detail === 'photo_network_failure') throw new Error(detail);
    throw new Error(response.status >= 500 ? 'provider_failure' : detail);
  }
  return data;
}

const errorMessages = {
  unsupported_image_format: 'This photo format is not supported. Choose a JPEG, PNG or WebP image.',
  photo_too_large: 'This photo is too large. Choose an image under 15 MB, then try again.',
  invalid_photo: 'This file could not be opened as a photograph. Choose another image.',
  upload_failed: 'The photo could not be prepared. Try another image or describe the issue.',
  photo_quota_exhausted: 'Photo analysis is temporarily at its request limit. Your photo is still here; try again later.',
  network_failure: 'The request did not reach Home Assist. Check your connection and retry.',
  photo_network_failure: 'Photo analysis could not reach the service. Your photo is still here; check your connection and retry.',
  photo_provider_unavailable: 'Photo analysis is temporarily unavailable. Your photo is still here; retry or describe the issue.',
  photo_analysis_failed: 'Photo analysis did not complete. Your photo is still here; retry or add a description.',
  provider_failure: 'The service check did not complete. Your details are still here; retry in a moment.',
  photo_unrecognizable: 'I could not identify the issue in this photo. Try a clearer photo or add a short description.',
  invalid_service_id: 'That service could not be opened. Try the recommendation again.',
  analysis_failed: 'The service check did not complete. Your details are still here; retry in a moment.',
};

function readableError(error) {
  return errorMessages[error?.message] || errorMessages.analysis_failed;
}

function setRecommendation(serviceId, result = {}) {
  const service = byId(serviceId);
  if (!service) {
    state.result = { status: 'unsupported', summary: 'No matching service was found in the verified catalogue.' };
    state.recommendedServiceId = null;
  } else {
    state.result = { ...result, status: 'recommend', recommendations: [service] };
    state.recommendedServiceId = service.id;
    state.selectedServiceOptions = optionList(service);
    state.selectedServiceOption = 0;
  }
  state.error = '';
  state.loading = false;
  state.screen = SCREEN.RECOMMENDATION;
  recommendationScreen();
}

function handleResult(data) {
  state.result = data;
  state.error = '';
  if (data.status === 'clarify') {
    if (state.clarificationCount >= 2) {
      state.result = { status: 'clarify-limit' };
      state.recommendedServiceId = null;
      state.loading = false;
      state.screen = SCREEN.RECOMMENDATION;
      recommendationScreen();
      return;
    }
    state.clarification = {
      question: data.question || 'Which option best describes it?',
      issueType: data.issue_type || 'other',
      options: Array.isArray(data.clarification_options) && data.clarification_options.length
        ? data.clarification_options
        : clarificationOptionsFor(data.issue_type, data.question),
      selectedIndex: -1,
      detail: '',
    };
    state.loading = false;
    state.screen = SCREEN.OPTIONAL_CLARIFICATION;
    clarificationScreen();
    return;
  }
  state.recommendedServiceId = data.status === 'recommend' ? data.recommendations?.[0]?.id || null : null;
  if (state.recommendedServiceId && !byId(state.recommendedServiceId)) {
    state.result = { status: 'unsupported' };
    state.recommendedServiceId = null;
  }
  state.loading = false;
  state.screen = SCREEN.RECOMMENDATION;
  recommendationScreen();
}

function clarificationOptionsFor(issueType, question) {
  if (issueType === 'ac') return clarificationOptionsForType('ac');
  if (issueType === 'tap') return clarificationOptionsForType('tap');
  if (issueType === 'pest') return clarificationOptionsForType('pest');
  if (issueType === 'sofa') return clarificationOptionsForType('sofa');
  if (/bath(room)?|kitchen/i.test(question || '')) return [
    { label: 'Bathroom', detail: 'Bathroom cleaning.' },
    { label: 'Kitchen', detail: 'Kitchen cleaning.' },
  ];
  if (/massage|spa/i.test(question || '') || /massage|spa/i.test(state.description)) return [
    { label: 'Massage for men', detail: 'At-home massage service options.' },
    { label: 'Spa at home for women', detail: 'At-home spa service options.' },
  ];
  if (/hair ?cut|haircut|for whom/i.test(question || '') || /hair ?cut|haircut/i.test(state.description)) return [
    { label: 'Haircut for men', detail: 'Men’s haircut options.' },
    { label: 'Haircut for women', detail: 'Women’s haircut options.' },
    { label: 'Haircut for boys', detail: 'Children’s haircut options for boys.' },
    { label: 'Haircut for girls', detail: 'Children’s haircut options for girls.' },
  ];
  return [
    { label: 'Describe what is happening', detail: 'Add a short detail so I can find the right service.' },
    { label: 'I’m not sure', detail: 'Try a clearer photo or another description.' },
  ];
}

function clarificationOptionsForType(type) {
  if (type === 'ac') return [
    { label: 'Not cooling', detail: 'The AC runs, but the room stays warm.' },
    { label: 'Water leaking', detail: 'Water is dripping from the AC unit.' },
    { label: 'Routine servicing', detail: 'It needs a regular clean and service.' },
  ];
  if (type === 'tap') return [
    { label: 'Water leaking from the tap', detail: 'The leak is at the faucet or handle.', service_id: 'tap_repair' },
    { label: 'Water leaking below the sink', detail: 'The leak is from the pipe or basin below.', service_id: 'wash_basin_leakage' },
    { label: 'Tap is not working properly', detail: 'The tap is stuck, loose or not working as expected.', service_id: 'tap_repair' },
    { label: 'Not sure', detail: 'A plumber can assess it and provide a quote.', service_id: 'plumber_consultation' },
  ];
  if (type === 'pest') return [
    { label: 'Cockroaches', detail: 'In the kitchen or bathroom.' },
    { label: 'Another pest', detail: 'A different pest is causing the problem.' },
  ];
  if (type === 'sofa') return [
    { label: 'Fabric sofa', detail: 'Upholstered fabric or cloth.' },
    { label: 'Leather sofa', detail: 'Leather or faux leather.' },
  ];
  return [
    { label: 'Describe what is happening', detail: 'Add a short detail so I can find the right service.' },
    { label: 'I’m not sure', detail: 'Try a clearer photo or another description.' },
  ];
}

async function analyze() {
  if (state.loading) return;
  state.description = document.querySelector('#need-description')?.value.trim() || document.querySelector('#home-description')?.value.trim() || state.description;
  if (!state.photo && !state.description.trim()) {
    state.error = 'Add a photo or describe what needs fixing.';
    inputScreen({ back: state.screen !== SCREEN.COMPLETED_BOOKING });
    return;
  }
  state.loading = true;
  state.error = '';
  state.screen = SCREEN.ANALYSING;
  analysingScreen();
  try {
    const data = state.photo
      ? await api('photo', { image_data: state.photo.base64, mime_type: 'image/jpeg', description: state.description })
      : await api('assess', { message: state.description });
    handleResult(data);
  } catch (error) {
    state.loading = false;
    state.error = readableError(error);
    state.screen = SCREEN.ANALYSING;
    analysingScreen();
  }
}

async function retryAnalysis() {
  state.error = '';
  await analyze();
}

function dataUrlFromBlob(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error('upload_failed'));
    reader.readAsDataURL(blob);
  });
}

async function detectedFormat(file) {
  const head = new Uint8Array(await file.slice(0, 16).arrayBuffer());
  if (head[0] === 0xff && head[1] === 0xd8 && head[2] === 0xff) return 'image/jpeg';
  if (head.length >= 8 && [137, 80, 78, 71, 13, 10, 26, 10].every((value, index) => head[index] === value)) return 'image/png';
  if (head.length >= 12 && String.fromCharCode(...head.slice(0, 4)) === 'RIFF' && String.fromCharCode(...head.slice(8, 12)) === 'WEBP') return 'image/webp';
  return null;
}

async function preparePhoto(file) {
  state.error = '';
  if (!file) return;
  if (file.size > 15 * 1024 * 1024) throw new Error('photo_too_large');
  const mime = await detectedFormat(file);
  if (!mime) throw new Error('unsupported_image_format');
  let bitmap;
  try { bitmap = await createImageBitmap(file); } catch { throw new Error('upload_failed'); }
  if (!bitmap.width || !bitmap.height) throw new Error('upload_failed');
  let dimension = Math.min(1280, Math.max(bitmap.width, bitmap.height));
  let blob = null;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const scale = dimension / Math.max(bitmap.width, bitmap.height);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) throw new Error('upload_failed');
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .82));
    if (blob && blob.size <= 600000) break;
    dimension = Math.floor(dimension * .78);
  }
  bitmap.close?.();
  if (!blob || blob.size > 650000) throw new Error('upload_failed');
  const dataUrl = await dataUrlFromBlob(blob);
  const comma = dataUrl.indexOf(',');
  if (!dataUrl.startsWith('data:image/jpeg;base64,') || comma < 0) throw new Error('upload_failed');
  const base64 = dataUrl.slice(comma + 1);
  if (!base64 || base64.length > 866668) throw new Error('photo_too_large');
  state.photo = { dataUrl, base64, format: mime, size: blob.size };
  state.error = '';
  inputScreen();
}

function closeCamera({ restoreFocus = true } = {}) {
  if (activeCameraStream) activeCameraStream.getTracks().forEach((track) => track.stop());
  activeCameraStream = null;
  cameraDialog?.remove();
  cameraDialog = null;
  if (restoreFocus) document.querySelector('[data-action="camera"]')?.focus();
}

function cameraFailureMessage(error) {
  if (error?.name === 'NotAllowedError' || error?.name === 'PermissionDeniedError') {
    return 'Camera access is blocked. Allow camera access for this site in your browser settings, then try again. You can also upload a photo.';
  }
  if (error?.name === 'NotFoundError' || error?.name === 'DevicesNotFoundError') {
    return 'No camera was found on this device. Upload a photo instead.';
  }
  if (error?.name === 'NotReadableError' || error?.name === 'TrackStartError') {
    return 'The camera may be in use by another app. Close that app and try again, or upload a photo.';
  }
  if (error?.name === 'SecurityError' || !window.isSecureContext) {
    return 'Camera access needs a secure connection. Open Home Assist over HTTPS, or upload a photo.';
  }
  return 'The camera could not be opened. Check your browser permissions or upload a photo.';
}

async function openCamera() {
  state.error = '';
  if (!navigator.mediaDevices?.getUserMedia || !window.isSecureContext) {
    state.error = cameraFailureMessage({ name: 'SecurityError' });
    inputScreen();
    return;
  }
  try {
    // Calling getUserMedia directly from this click keeps the browser's permission prompt user-initiated.
    activeCameraStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1280 },
        height: { ideal: 960 },
      },
    });
    cameraDialog = document.createElement('section');
    cameraDialog.className = 'camera-dialog';
    cameraDialog.setAttribute('role', 'dialog');
    cameraDialog.setAttribute('aria-modal', 'true');
    cameraDialog.setAttribute('aria-label', 'Take a household photo');
    cameraDialog.innerHTML = `<div class="camera-top"><div><strong>Take a photo</strong><small>Keep the problem in view</small></div><button class="camera-close" data-action="close-camera" aria-label="Close camera">${icon('close')}</button></div><video class="camera-video" autoplay muted playsinline></video><div class="camera-bottom"><button class="button button-secondary" data-action="close-camera">Cancel</button><button class="button button-primary" data-action="capture-camera" disabled>Take photo</button></div>`;
    document.body.appendChild(cameraDialog);
    const video = cameraDialog.querySelector('video');
    const capture = cameraDialog.querySelector('[data-action="capture-camera"]');
    video.srcObject = activeCameraStream;
    video.addEventListener('loadedmetadata', () => { capture.disabled = !video.videoWidth; }, { once: true });
    await video.play();
    if (video.videoWidth) capture.disabled = false;
  } catch (error) {
    closeCamera({ restoreFocus: false });
    state.error = cameraFailureMessage(error);
    inputScreen();
  }
}

async function captureCameraPhoto() {
  const video = cameraDialog?.querySelector('video');
  if (!video?.videoWidth || !video.videoHeight) return;
  const scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
  canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
  const context = canvas.getContext('2d', { alpha: false });
  if (!context) {
    closeCamera();
    state.error = 'The photo could not be prepared. Try uploading an image instead.';
    inputScreen();
    return;
  }
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .92));
  closeCamera({ restoreFocus: false });
  if (!blob) {
    state.error = 'The photo could not be prepared. Try uploading an image instead.';
    inputScreen();
    return;
  }
  try { await preparePhoto(blob); }
  catch (error) {
    state.error = readableError(error);
    inputScreen();
  }
}

function selectedClarification() {
  const index = state.clarification?.selectedIndex;
  return Number.isInteger(index) ? state.clarification.options[index] : null;
}

function deterministicClarificationService(option) {
  if (option?.service_id) return option.service_id;
  const issue = state.clarification?.issueType;
  const text = `${option?.label || ''} ${option?.detail || ''} ${state.description}`.toLowerCase();
  if (issue === 'ac') return /routine|service|clean/i.test(option?.label || '') ? 'ac_service' : 'ac_repair';
  if (issue === 'tap') {
    if (/below|sink|basin/i.test(option?.label || '')) return 'wash_basin_leakage';
    if (/not sure/i.test(option?.label || '')) return 'plumber_consultation';
    return 'tap_repair';
  }
  if (issue === 'pest' && /cockroach|roach/i.test(text)) return 'pest';
  if (issue === 'sofa' && /fabric|cloth/i.test(text)) return 'sofa';
  if (/massage for men/i.test(text)) return 'massage_men';
  if (/spa at home for women/i.test(text)) return 'spa_women';
  if (/haircut for men/i.test(text)) return 'haircut_men';
  if (/haircut for women/i.test(text)) return 'haircut_women';
  if (/haircut for boys/i.test(text)) return 'haircut_boys';
  if (/haircut for girls/i.test(text)) return 'haircut_girls';
  if (/bathroom/i.test(text)) return 'bathroom';
  if (/kitchen/i.test(text)) return 'kitchen';
  if (/fan/i.test(text)) return 'fan_cleaning';
  if (/geyser|water heater/i.test(text)) return 'geyser';
  if (/tap|sink|pipe|plumb/i.test(text)) return 'plumber';
  return null;
}

async function continueClarification() {
  const option = selectedClarification();
  const extra = document.querySelector('#clarification-detail')?.value.trim() || '';
  if (!option && !extra) {
    state.error = 'Choose an option or add a short detail.';
    clarificationScreen();
    return;
  }
  if (option?.result_status === 'unsupported') {
    state.result = { status: 'unsupported', summary: option.result_summary || 'There is no exact matching service for that selection in this Bengaluru catalogue.' };
    state.recommendedServiceId = null;
    state.error = '';
    state.screen = SCREEN.RECOMMENDATION;
    recommendationScreen();
    return;
  }
  const match = deterministicClarificationService(option);
  if (match && byId(match)) {
    state.description = [state.description, option?.label, extra].filter(Boolean).join('. ');
    setRecommendation(match, { tools: ['Need Assessment', 'Service Match', 'Rate Card'] });
    return;
  }
  if (match) {
    state.result = { status: 'unsupported', summary: 'There is no exact matching service for that selection in this Bengaluru catalogue.' };
    state.recommendedServiceId = null;
    state.error = '';
    state.screen = SCREEN.RECOMMENDATION;
    recommendationScreen();
    return;
  }
  state.clarificationCount += 1;
  state.description = [state.description, state.clarification?.question, option?.label, extra].filter(Boolean).join('. ');
  state.error = '';
  await analyze();
}

function shortcut(serviceId) {
  const item = SHORTCUTS.find((entry) => entry.serviceId === serviceId);
  if (!item || !byId(serviceId)) return;
  state.photo = null;
  state.description = item.description;
  state.clarification = null;
  state.clarificationCount = 0;
  state.error = '';
  // The supplied household shortcuts resolve to verified catalogue IDs without a model call.
  setRecommendation(serviceId, { tools: ['Service Match', 'Rate Card'], ai: { used: false } });
}

function openInput() {
  state.photo = null;
  state.description = '';
  state.clarification = null;
  state.clarificationCount = 0;
  state.result = null;
  state.recommendedServiceId = null;
  state.error = '';
  state.screen = SCREEN.INPUT;
  inputScreen();
}

function reset() {
  Object.assign(state, {
    screen: SCREEN.COMPLETED_BOOKING, photo: null, description: '', clarification: null,
    recommendedServiceId: null, selectedServiceOptions: [], selectedServiceOption: 0,
    error: '', loading: false, result: null, recipient: false, fromRecipient: false, clarificationCount: 0,
  });
  history.replaceState(null, '', location.pathname);
  document.title = 'Home Assist | Urban Company';
  completedBooking();
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function renderCurrent() {
  switch (state.screen) {
    case SCREEN.INPUT: inputScreen(); break;
    case SCREEN.ANALYSING: analysingScreen(); break;
    case SCREEN.OPTIONAL_CLARIFICATION: clarificationScreen(); break;
    case SCREEN.RECOMMENDATION: recommendationScreen(); break;
    case SCREEN.SERVICE_SELECTION: serviceSelectionScreen(); break;
    case SCREEN.REVIEW: reviewScreen(); break;
    default: completedBooking();
  }
}

async function copyShareLink() {
  const service = selectedService();
  if (!service) return;
  try {
    const data = await api('share', { service_ids: [service.id] });
    const url = new URL(data.path, location.origin);
    await navigator.clipboard.writeText(url.href);
    state.error = '';
    const button = document.querySelector('[data-action="copy-share"]');
    if (button) { button.textContent = 'Recommendation link copied'; setTimeout(() => { if (button.isConnected) button.textContent = 'Copy recommendation link'; }, 1800); }
  } catch (error) {
    if (error instanceof TypeError) {
      state.error = 'Copy is unavailable in this browser. Open a WhatsApp sharing option instead.';
      recommendationScreen();
      return;
    }
    state.error = readableError(error);
    recommendationScreen();
  }
}

async function openWhatsApp(role, serviceId) {
  const service = byId(serviceId);
  if (!service) return;
  const popup = window.open('about:blank', '_blank');
  try {
    const data = await api('share', { service_ids: [service.id] });
    const url = new URL(data.path, location.origin);
    const text = whatsappText(service, role, url.href);
    const destination = `https://wa.me/?text=${encodeURIComponent(text)}`;
    if (popup) popup.location.replace(destination);
    else {
      await navigator.clipboard.writeText(text);
      state.error = 'The recommendation message is copied. Paste it into WhatsApp.';
      recommendationScreen();
    }
  } catch (error) {
    if (popup) popup.close();
    state.error = readableError(error);
    recommendationScreen();
  }
}

document.addEventListener('click', async (event) => {
  const target = event.target.closest('[data-action],[data-shortcut],[data-clarification],[data-service-option],[data-share-role]');
  if (!target) return;
  if (target.dataset.shareRole) { event.preventDefault(); await openWhatsApp(target.dataset.shareRole, target.dataset.serviceId); return; }
  if (target.dataset.shortcut) { shortcut(target.dataset.shortcut); return; }
  if (target.dataset.clarification !== undefined) {
    state.clarification.selectedIndex = Number(target.dataset.clarification);
    state.error = '';
    clarificationScreen();
    return;
  }
  if (target.dataset.serviceOption !== undefined) {
    state.selectedServiceOption = Number(target.dataset.serviceOption);
    serviceSelectionScreen();
    return;
  }
  const action = target.dataset.action;
  if (action === 'open-input') openInput();
  else if (action === 'camera') await openCamera();
  else if (action === 'close-camera') closeCamera();
  else if (action === 'capture-camera') await captureCameraPhoto();
  else if (action === 'use-tap-example') shortcut('plumber');
  else if (action === 'upload') document.querySelector('#file-picker')?.click();
  else if (action === 'remove-photo') { state.photo = null; state.error = ''; inputScreen(); }
  else if (action === 'find' || action === 'retry') await analyze();
  else if (action === 'text-find') {
    state.description = document.querySelector('#home-description')?.value.trim() || '';
    if (!state.description) { state.error = 'Describe what needs fixing first.'; completedBooking(); return; }
    await analyze();
  } else if (action === 'continue-clarification') await continueClarification();
  else if (action === 'edit') inputScreen();
  else if (action === 'select-service' || action === 'details') serviceSelectionScreen();
  else if (action === 'review') reviewScreen();
  else if (action === 'back-to-recommendation') recommendationScreen();
  else if (action === 'back-to-options') serviceSelectionScreen();
  else if (action === 'simulate') simulatedFinish();
  else if (action === 'another') openInput();
  else if (action === 'copy-share') await copyShareLink();
  else if (action === 'reset' || action === 'home') reset();
  else if (action === 'bookings') { state.screen = SCREEN.COMPLETED_BOOKING; shell(`<h1 class="title">Bookings</h1><article class="booking">${image(ASSET + 'deep-clean.svg', 'Home after a deep cleaning')}<div class="booking-copy"><div class="booking-state">${icon('check')} Completed</div><p class="booking-title">Full home deep cleaning</p><p class="booking-meta">Bengaluru · Demo booking</p></div></article><p class="small">This simulated completed booking is part of the Home Assist concept.</p>`, 'bookings'); }
  else if (action === 'profile') { shell(`<h1 class="title">Profile</h1><div class="options"><div class="option"><span><strong>Saved addresses</strong></span></div><div class="option"><span><strong>Help and support</strong></span></div><div class="option"><span><strong>About Urban Company</strong></span></div></div>`, 'profile'); }
  else if (action === 'back') {
    state.error = '';
    if (state.screen === SCREEN.OPTIONAL_CLARIFICATION) { state.screen = SCREEN.INPUT; inputScreen(); }
    else if (state.screen === SCREEN.SERVICE_SELECTION) recommendationScreen();
    else if (state.screen === SCREEN.REVIEW) serviceSelectionScreen();
    else if (state.screen === SCREEN.ANALYSING) inputScreen();
    else completedBooking();
  }
});

document.addEventListener('input', (event) => {
  if (event.target.matches('#need-description,#home-description')) {
    state.description = event.target.value;
    const find = document.querySelector('[data-action="find"]');
    if (find) find.disabled = !state.photo && !state.description.trim();
  }
  if (event.target.matches('#clarification-detail') && state.clarification) state.clarification.detail = event.target.value;
});

document.addEventListener('change', async (event) => {
  if (!event.target.matches('#file-picker')) return;
  const file = event.target.files?.[0];
  if (!file) return;
  try { await preparePhoto(file); }
  catch (error) {
    state.error = readableError(error);
    state.screen = SCREEN.INPUT;
    inputScreen();
  }
  event.target.value = '';
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && cameraDialog) closeCamera();
});
window.addEventListener('pagehide', () => closeCamera({ restoreFocus: false }));

async function initialize() {
  try {
    const data = await api('catalogue');
    state.catalogue = Array.isArray(data.services) ? data.services : [];
    state.catalogueVersion = data.version || '';
  } catch {
    state.catalogue = [];
  }
  const query = new URLSearchParams(location.search);
  const serviceId = query.get('services');
  if (serviceId && query.get('recipient') === '1') {
    try {
      const result = await api(`recommendation?${new URLSearchParams({ services: serviceId, v: query.get('v') || '' })}`);
      const service = result.recommendations?.[0];
      if (service && service.id === serviceId && byId(serviceId)) recipientPage(byId(serviceId));
      else reset();
    } catch { reset(); }
    return;
  }
  completedBooking();
}

initialize();