import js from '@eslint/js';
import globals from 'globals';

export default [
  {
    // The two files become one inline <script>, so they are plain scripts sharing one scope.
    files: ['src/*.js'],
    languageOptions: {
      sourceType: 'script',
      // app.js declares its own `focus` (the orb's), which shadows window.focus on purpose.
      globals: { ...globals.browser, focus: 'off' },
    },
    rules: {
      ...js.configs.recommended.rules,
      // Only names inside functions: the browser tests drive the page through its top-level ones.
      'no-unused-vars': ['error', { vars: 'local', args: 'none', caughtErrors: 'none' }],
      'no-empty': ['error', { allowEmptyCatch: true }],
      // `<\/script>` needs its escape, or it would end the inline script.
      'no-useless-escape': 'off',
      'no-useless-assignment': 'off',
      'preserve-caught-error': 'off',
    },
  },
  {
    files: ['tests/*.js', 'eslint.config.js'],
    languageOptions: { globals: globals.node },
    rules: js.configs.recommended.rules,
  },
];
