import 'vuetify/styles'
import '@mdi/font/css/materialdesignicons.css'
import '@fontsource/roboto/300.css'
import '@fontsource/roboto/400.css'
import '@fontsource/roboto/500.css'
import '@fontsource/roboto/700.css'
import { createVuetify } from 'vuetify'
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'

const savedTheme = localStorage.getItem('vass-theme') || 'dark'

export default createVuetify({
  components,
  directives,
  theme: {
    defaultTheme: savedTheme,
    themes: {
      dark: {
        dark: true,
        colors: {
          primary: '#03a9f4',
          background: '#181818',
          surface: '#232323',
          'surface-variant': '#2d2d2d',
        },
      },
      light: {
        dark: false,
        colors: {
          // el azul del dark pierde contraste sobre blanco: un escalón más
          // oscuro hace de texto legible en el recuadro azul de SettingRow
          primary: '#0288d1',
          background: '#f2f3f5',
          surface: '#ffffff',
          'surface-variant': '#e6e8eb',
        },
      },
    },
  },
})
