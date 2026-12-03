const install = document.querySelector('#install');
const installButton = document.querySelector('#install-button');
if (matchMedia('(display-mode: standalone)').matches || navigator.standalone) {
    install.hidden = true;
}
window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installButton.hidden = false;
    installButton.onclick = async () => {
        await event.prompt();
        installButton.hidden = true;
    };
});
window.addEventListener('appinstalled', () => { install.hidden = true; });
