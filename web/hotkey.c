/* Register one explicit application shortcut. No keyboard monitoring is needed. */
#include <Carbon/Carbon.h>
#include <stdio.h>
#include <unistd.h>

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    /* One release per keystroke, even when the keys are held down. */
    EventTypeSpec type = {kEventClassKeyboard, kEventHotKeyReleased};
    EventHotKeyID id = {0x47544f44, 1};
    EventHotKeyRef hotkey = NULL;
    EventTargetRef target = GetEventDispatcherTarget();
    if (RegisterEventHotKey(kVK_ANSI_A, optionKey | shiftKey, id, target, 0, &hotkey) != noErr)
        return 2;
    puts("ready");
    EventRef event;
    pid_t parent = getppid();
    while (getppid() == parent && parent != 1) {
        OSStatus status = ReceiveNextEvent(1, &type, 2.0, true, &event);
        if (status == eventLoopTimedOutErr)
            continue;
        if (status != noErr)
            break;
        EventHotKeyID pressed;
        if (GetEventParameter(event, kEventParamDirectObject, typeEventHotKeyID, NULL,
                              sizeof(pressed), NULL, &pressed) == noErr &&
            pressed.signature == id.signature && pressed.id == id.id)
            puts("analyze");
        ReleaseEvent(event);
    }
    UnregisterEventHotKey(hotkey);
    return 0;
}
