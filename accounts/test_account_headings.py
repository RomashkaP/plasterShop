import json
import os
import re
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm, SetPasswordForm
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings

from .forms import ChangeUsernameForm, CustomRegisterForm, EmailVerificationForm, LoginForm


@skipUnless(os.environ.get('ACCOUNT_TEST_CHROME'), 'Set ACCOUNT_TEST_CHROME to run the layout test.')
@override_settings(STORAGES={
    **settings.STORAGES,
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AccountHeadingLayoutTests(SimpleTestCase):
    def test_headings_wrap_only_between_words(self):
        pages = [
            ('email_code_confirmation_page', {'form': EmailVerificationForm()}),
            ('registration_page', {'form': CustomRegisterForm()}),
            ('login_page', {'form': LoginForm()}),
            ('change_username_page', {'form': ChangeUsernameForm()}),
            ('profile_page', {}),
            ('password_reset_form', {'form': PasswordResetForm()}),
            ('password_reset_done', {}),
            ('password_reset_confirm', {'validlink': True, 'form': SetPasswordForm(User())}),
            ('password_reset_confirm', {'validlink': False}),
            ('password_reset_complete', {}),
        ]
        static_url = (settings.BASE_DIR / 'static').as_uri() + '/'
        with TemporaryDirectory() as directory:
            root = Path(directory)
            filenames = []
            for index, (name, context) in enumerate(pages):
                filename = f'{name}-{index}.html'
                html = render_to_string(f'accounts/{name}.html', context)
                (root / filename).write_text(html.replace('/static/', static_url), encoding='utf-8')
                filenames.append(filename)
            harness = root / 'headings.html'
            harness.write_text(
                '<!doctype html><meta charset="utf-8"><body><script>'
                f'const pages = {json.dumps(filenames)};' + HEADING_CHECK + '</script>',
                encoding='utf-8',
            )
            result = run([
                os.environ['ACCOUNT_TEST_CHROME'], '--headless', '--allow-file-access-from-files',
                '--disable-background-networking', '--virtual-time-budget=10000', '--dump-dom',
                f'--user-data-dir={root / "chrome"}', harness.as_uri(),
            ], capture_output=True, encoding='utf-8', errors='replace', timeout=45, check=True)
        outcome = re.search(r'<body data-result="([^"]+)">', result.stdout)
        self.assertIsNotNone(outcome, 'Chrome did not finish checking the headings.')
        self.assertEqual(outcome[1], 'pass')


HEADING_CHECK = r"""
async function checkHeading(page, width) {
    const frame = document.createElement('iframe');
    frame.width = width;
    frame.height = 1000;
    await new Promise(resolve => {
        frame.onload = resolve;
        frame.src = page;
        document.body.append(frame);
    });
    const doc = frame.contentDocument;
    await doc.fonts.ready;
    const heading = doc.querySelector('.fw-account__panel h1');
    const font = frame.contentWindow.getComputedStyle(heading);
    if (frame.contentWindow.innerWidth !== width ||
        ![...doc.fonts].some(face => face.family.includes('Cormorant Garamond') && face.status === 'loaded') ||
        !font.fontFamily.startsWith('"Cormorant Garamond"')) {
        throw Error(`${page} at ${width}px: viewport or heading font unavailable`);
    }
    const bounds = heading.getBoundingClientRect();
    const text = heading.firstChild;
    for (const word of text.data.matchAll(/\S+/g)) {
        const range = doc.createRange();
        range.setStart(text, word.index);
        range.setEnd(text, word.index + word[0].length);
        const rects = range.getClientRects();
        if (rects.length !== 1 || rects[0].left < bounds.left - 1 || rects[0].right > bounds.right + 1) {
            throw Error(`${page} at ${width}px: ${word[0]} splits or overflows`);
        }
    }
    frame.remove();
}

Promise.all(pages.flatMap(page => [320, 390, 1440].map(width => checkHeading(page, width))))
    .then(() => { document.body.dataset.result = 'pass'; })
    .catch(error => { document.body.dataset.result = error.message; });
"""
