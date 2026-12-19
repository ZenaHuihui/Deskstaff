/**
 * 12 bespoke crisp SVG portraits (100% offline, zero external image deps).
 * Preserved from original Deskstaff design assets.
 */
interface PortraitCfg {
  bg?: string
  skin?: string
  hair?: string
  shirt?: string
  tie?: string
  hairStyle?: 'neat' | 'buns' | 'bob' | 'spiky' | 'sharp' | 'wavy' | 'zen' | 'ponytail' | 'minimal'
  glasses?: 'none' | 'rect' | 'round'
  mouth?: 'smile' | 'grin' | 'smirk' | 'flat'
  eyes?: 'normal' | 'wink' | 'gentle' | 'sharp' | 'cool'
  accessory?: 'none' | 'headphones' | 'beret' | 'hairclip' | 'bowtie' | 'mustache'
  blush?: boolean
}

function makePortrait(cfg: PortraitCfg): string {
  const {
    bg = '#dbeafe',
    skin = '#fde2cc',
    hair = '#1e293b',
    shirt = '#334155',
    tie = '',
    hairStyle = 'neat',
    glasses = 'none',
    mouth = 'smile',
    eyes = 'normal',
    accessory = 'none',
    blush = false,
  } = cfg

  let hairBack = ''
  let hairFront = ''

  if (hairStyle === 'neat') {
    hairBack = `<path d="M24 44 C24 18, 76 18, 76 44 L76 54 L24 54 Z" fill="${hair}"/>`
    hairFront = `<path d="M24 42 C26 22, 74 20, 76 40 C66 32, 46 28, 24 42 Z" fill="${hair}"/>`
  } else if (hairStyle === 'buns') {
    hairBack = `<circle cx="22" cy="24" r="11" fill="${hair}"/><circle cx="78" cy="24" r="11" fill="${hair}"/><path d="M24 46 C24 18, 76 18, 76 46 L76 62 L24 62 Z" fill="${hair}"/>`
    hairFront = `<path d="M25 40 C30 22, 70 22, 75 40 C64 31, 36 31, 25 40 Z" fill="${hair}"/>`
  } else if (hairStyle === 'bob') {
    hairBack = `<path d="M20 48 C20 18, 80 18, 80 48 L82 74 C74 76, 68 74, 66 70 L34 70 C32 74, 26 76, 18 74 Z" fill="${hair}"/>`
    hairFront = `<path d="M24 42 C28 22, 72 22, 76 42 C64 30, 48 34, 38 30 C32 34, 27 38, 24 42 Z" fill="${hair}"/>`
  } else if (hairStyle === 'spiky') {
    hairBack = `<path d="M23 45 C22 18, 78 18, 77 45 L75 56 L25 56 Z" fill="${hair}"/>`
    hairFront = `<path d="M22 40 L30 22 L38 30 L48 16 L58 29 L68 20 L78 40 C64 31, 36 31, 22 40 Z" fill="${hair}"/>`
  } else if (hairStyle === 'sharp') {
    hairBack = `<path d="M21 48 C21 17, 79 17, 79 48 L80 78 L66 72 L34 72 L20 78 Z" fill="${hair}"/>`
    hairFront = `<path d="M23 42 C25 20, 75 20, 77 42 C65 28, 52 26, 23 42 Z" fill="${hair}"/>`
  } else if (hairStyle === 'wavy') {
    hairBack = `<path d="M19 48 C19 17, 81 17, 81 48 C84 62, 80 76, 72 80 L28 80 C20 76, 16 62, 19 48 Z" fill="${hair}"/>`
    hairFront = `<path d="M23 42 C28 21, 72 21, 77 42 C64 34, 54 27, 42 35 C34 32, 28 36, 23 42 Z" fill="${hair}"/>`
  } else if (hairStyle === 'zen') {
    hairBack = `<circle cx="50" cy="17" r="9" fill="${hair}"/><path d="M24 46 C24 20, 76 20, 76 46 L75 62 L25 62 Z" fill="${hair}"/>`
    hairFront = `<path d="M25 40 C30 22, 70 22, 75 40 C60 30, 40 30, 25 40 Z" fill="${hair}"/>`
  } else if (hairStyle === 'ponytail') {
    hairBack = `<path d="M68 22 C86 24, 90 48, 82 66 C74 56, 72 42, 66 34 Z" fill="${hair}"/><path d="M24 46 C24 19, 76 19, 76 46 L74 58 L26 58 Z" fill="${hair}"/>`
    hairFront = `<path d="M24 41 C28 21, 72 21, 76 41 C62 32, 38 32, 24 41 Z" fill="${hair}"/>`
  } else if (hairStyle === 'minimal') {
    hairBack = `<path d="M25 45 C25 19, 75 19, 75 45 L75 54 L25 54 Z" fill="${hair}"/>`
    hairFront = `<path d="M25 40 C27 21, 73 21, 75 40 L25 40 Z" fill="${hair}"/>`
  }

  let eyesSvg = ''
  if (eyes === 'normal') {
    eyesSvg = `<circle cx="40" cy="50" r="2.8" fill="#0f172a"/><circle cx="60" cy="50" r="2.8" fill="#0f172a"/><circle cx="41" cy="49" r="0.9" fill="#fff"/><circle cx="61" cy="49" r="0.9" fill="#fff"/>`
  } else if (eyes === 'wink') {
    eyesSvg = `<circle cx="40" cy="50" r="2.9" fill="#0f172a"/><circle cx="41" cy="49" r="0.9" fill="#fff"/><path d="M55 50 Q60 46 65 50" fill="none" stroke="#0f172a" stroke-width="2.4" stroke-linecap="round"/>`
  } else if (eyes === 'gentle') {
    eyesSvg = `<path d="M35 50 Q40 46 45 50" fill="none" stroke="#0f172a" stroke-width="2.2" stroke-linecap="round"/><path d="M55 50 Q60 46 65 50" fill="none" stroke="#0f172a" stroke-width="2.2" stroke-linecap="round"/>`
  } else if (eyes === 'sharp') {
    eyesSvg = `<path d="M34 44 L45 46" stroke="${hair}" stroke-width="2" stroke-linecap="round"/><path d="M66 44 L55 46" stroke="${hair}" stroke-width="2" stroke-linecap="round"/><circle cx="40" cy="50" r="2.6" fill="#0f172a"/><circle cx="60" cy="50" r="2.6" fill="#0f172a"/>`
  } else if (eyes === 'cool') {
    eyesSvg = `<line x1="35" y1="45" x2="45" y2="45" stroke="${hair}" stroke-width="2" stroke-linecap="round"/><line x1="55" y1="45" x2="65" y2="45" stroke="${hair}" stroke-width="2" stroke-linecap="round"/><ellipse cx="40" cy="50" rx="2.6" ry="1.9" fill="#0f172a"/><ellipse cx="60" cy="50" rx="2.6" ry="1.9" fill="#0f172a"/>`
  }

  let glassesSvg = ''
  if (glasses === 'rect') {
    glassesSvg = `<rect x="31" y="45" width="16" height="10" rx="2" fill="rgba(255,255,255,0.22)" stroke="#0f172a" stroke-width="1.8"/><rect x="53" y="45" width="16" height="10" rx="2" fill="rgba(255,255,255,0.22)" stroke="#0f172a" stroke-width="1.8"/><line x1="47" y1="50" x2="53" y2="50" stroke="#0f172a" stroke-width="1.8"/>`
  } else if (glasses === 'round') {
    glassesSvg = `<circle cx="40" cy="50" r="7.5" fill="rgba(255,255,255,0.2)" stroke="#334155" stroke-width="1.7"/><circle cx="60" cy="50" r="7.5" fill="rgba(255,255,255,0.2)" stroke="#334155" stroke-width="1.7"/><line x1="47.5" y1="50" x2="52.5" y2="50" stroke="#334155" stroke-width="1.7"/>`
  }

  let mouthSvg = ''
  if (mouth === 'smile') {
    mouthSvg = `<path d="M43 62 Q50 68 57 62" fill="none" stroke="#9a3412" stroke-width="2.1" stroke-linecap="round"/>`
  } else if (mouth === 'grin') {
    mouthSvg = `<path d="M42 60 Q50 70 58 60 Z" fill="#ffffff" stroke="#9a3412" stroke-width="1.8"/>`
  } else if (mouth === 'smirk') {
    mouthSvg = `<path d="M44 63 Q52 64 58 59" fill="none" stroke="#9a3412" stroke-width="2.1" stroke-linecap="round"/>`
  } else if (mouth === 'flat') {
    mouthSvg = `<line x1="44" y1="63" x2="56" y2="63" stroke="#64748b" stroke-width="2" stroke-linecap="round"/>`
  }

  let accessorySvg = ''
  if (accessory === 'headphones') {
    accessorySvg = `<path d="M22 46 C22 14, 78 14, 78 46" fill="none" stroke="#0284c7" stroke-width="4"/><rect x="17" y="42" width="7" height="16" rx="3" fill="#0f172a"/><rect x="76" y="42" width="7" height="16" rx="3" fill="#0f172a"/>`
  } else if (accessory === 'beret') {
    accessorySvg = `<path d="M22 30 C26 12, 72 10, 80 26 C64 24, 38 25, 22 30 Z" fill="#7c3aed"/><circle cx="52" cy="14" r="2.6" fill="#5b21b6"/>`
  } else if (accessory === 'hairclip') {
    accessorySvg = `<rect x="61" y="34" width="10" height="3.2" rx="1.5" transform="rotate(14 66 35)" fill="#f43f5e"/>`
  } else if (accessory === 'bowtie') {
    accessorySvg = `<polygon points="42,84 50,88 42,92" fill="#0f172a"/><polygon points="58,84 50,88 58,92" fill="#0f172a"/><circle cx="50" cy="88" r="2.2" fill="#334155"/>`
  } else if (accessory === 'mustache') {
    accessorySvg = `<path d="M41 59 Q46 56 50 59 Q54 56 59 59" fill="none" stroke="${hair}" stroke-width="2.4" stroke-linecap="round"/>`
  }

  const blushSvg = blush
    ? `<ellipse cx="33" cy="57" rx="4.2" ry="2.2" fill="#fb7185" opacity="0.38"/><ellipse cx="67" cy="57" rx="4.2" ry="2.2" fill="#fb7185" opacity="0.38"/>`
    : ''

  const tieSvg = tie
    ? `<polygon points="46,82 54,82 52,102 48,102" fill="${tie}"/>`
    : ''

  return `<svg viewBox="0 0 100 116" xmlns="http://www.w3.org/2000/svg" style="width:100%;height:100%;display:block;" aria-hidden="true">
    <rect width="100" height="116" fill="${bg}"/>
    <circle cx="50" cy="108" r="46" fill="rgba(255,255,255,0.28)"/>
    ${hairBack}
    <rect x="43" y="70" width="14" height="16" rx="5" fill="${skin}"/>
    <path d="M16 116 C18 90, 32 82, 50 82 C68 82, 82 90, 84 116 Z" fill="${shirt}"/>
    <polygon points="43,82 50,92 57,82" fill="#ffffff"/>
    ${tieSvg}
    <circle cx="26" cy="52" r="5" fill="${skin}"/>
    <circle cx="74" cy="52" r="5" fill="${skin}"/>
    <rect x="28" y="28" width="44" height="46" rx="20" fill="${skin}"/>
    ${blushSvg}
    ${eyesSvg}
    ${glassesSvg}
    ${mouthSvg}
    ${hairFront}
    ${accessorySvg}
  </svg>`
}

export const PORTRAIT_MAP: Record<string, string> = {
  sec_lin_strict: makePortrait({ bg: '#dbeafe', skin: '#f8d8c0', hair: '#1e293b', shirt: '#1e3a8a', tie: '#38bdf8', hairStyle: 'neat', glasses: 'rect', eyes: 'normal', mouth: 'flat' }),
  sec_su_humor: makePortrait({ bg: '#ffedd5', skin: '#fde2cc', hair: '#9a3412', shirt: '#ea580c', hairStyle: 'buns', eyes: 'wink', mouth: 'grin', blush: true }),
  sec_wen_gentle: makePortrait({ bg: '#fce7f3', skin: '#ffe4d6', hair: '#4c1d3d', shirt: '#db2777', hairStyle: 'bob', eyes: 'gentle', mouth: 'smile', accessory: 'hairclip', blush: true }),
  sec_lu_geek: makePortrait({ bg: '#e0f2fe', skin: '#f6d5bc', hair: '#0f172a', shirt: '#0369a1', hairStyle: 'spiky', glasses: 'rect', eyes: 'cool', mouth: 'smirk', accessory: 'headphones' }),
  sec_gu_toxic: makePortrait({ bg: '#fee2e2', skin: '#fde3d2', hair: '#18181b', shirt: '#991b1b', tie: '#18181b', hairStyle: 'sharp', eyes: 'sharp', mouth: 'smirk' }),
  sec_chen_creative: makePortrait({ bg: '#ede9fe', skin: '#fde2cc', hair: '#3b0764', shirt: '#7c3aed', hairStyle: 'wavy', eyes: 'normal', mouth: 'grin', accessory: 'beret', blush: true }),
  sec_zhou_zen: makePortrait({ bg: '#d1fae5', skin: '#f5d6be', hair: '#1f2937', shirt: '#047857', hairStyle: 'zen', glasses: 'round', eyes: 'gentle', mouth: 'smile' }),
  sec_he_butler: makePortrait({ bg: '#e2e8f0', skin: '#f4d3ba', hair: '#475569', shirt: '#0f172a', hairStyle: 'neat', glasses: 'round', eyes: 'normal', mouth: 'smile', accessory: 'bowtie' }),
  sec_bai_academia: makePortrait({ bg: '#dbeafe', skin: '#f9dcc4', hair: '#1e293b', shirt: '#1d4ed8', tie: '#93c5fd', hairStyle: 'neat', glasses: 'round', eyes: 'normal', mouth: 'flat' }),
  sec_tang_energy: makePortrait({ bg: '#fef3c7', skin: '#ffe2cc', hair: '#78350f', shirt: '#d97706', hairStyle: 'ponytail', eyes: 'wink', mouth: 'grin', blush: true }),
  sec_shen_minimal: makePortrait({ bg: '#e2e8f0', skin: '#f3d5be', hair: '#0f172a', shirt: '#334155', hairStyle: 'minimal', eyes: 'cool', mouth: 'flat' }),
  sec_xia_chaos: makePortrait({ bg: '#fae8ff', skin: '#fde0c8', hair: '#3b0764', shirt: '#a21caf', hairStyle: 'bob', eyes: 'sharp', mouth: 'smirk', blush: true }),
}

export function getPortraitSvg(id: string): string {
  return PORTRAIT_MAP[id] || PORTRAIT_MAP.sec_lin_strict
}
