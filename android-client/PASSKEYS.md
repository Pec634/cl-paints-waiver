# Passkeys in the Android apps

Install the rebuilt client or POS preview APK and update Android System WebView.
Passkeys run through Android Credential Manager inside the existing signed-in
WebView; PIN and email-code sign-in remain available.

The current portal origin is `https://cl-paints-waiver.onrender.com`. Both apps
declare that association, and the server publishes its authorized app signing
certificates at `/.well-known/assetlinks.json`.

The default association authorizes only the preview apps signed with the local
certificate recorded in `../android_passkey_certificates.json`. Only public
certificate fingerprints are committed. No private signing key is included.
For a different build/signing certificate, the owner must update **Manage
passkeys → Android app sign-in**. Use `gradlew :app:signingReport :pos:signingReport`
to inspect local fingerprints, or the Play Console App Signing certificate for
Play Store packages. Never substitute a release upload certificate for the
certificate that actually signs the installed app.

After deployment:

1. Sign in normally on the user's own device.
2. Open **Manage passkeys** (clients: **Account settings**).
3. Choose **Add a passkey**, name it and approve the Android prompt.
4. Sign out and choose **Sign in with a passkey**. Check that the expected
   account and staff permissions load.
5. Check that cancelling the prompt leaves normal sign-in available.

Changing the portal hostname also requires updating the apps' `passkeys.xml`
association. Existing credentials cannot simply be moved between origins.
