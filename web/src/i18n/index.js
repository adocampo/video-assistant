import { createI18n } from 'vue-i18n'
import en from './en.json'
import es from './es.json'

// English is the base locale; the user picks one and it is remembered in localStorage.
const saved = localStorage.getItem('vass-locale') || 'en'

export const i18n = createI18n({
  legacy: false,
  locale: saved,
  fallbackLocale: 'en',
  messages: { en, es },
})

export function setLocale(lang) {
  i18n.global.locale.value = lang
  localStorage.setItem('vass-locale', lang)
}
