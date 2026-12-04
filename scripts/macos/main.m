// SPDX-License-Identifier: GPL-3.0-or-later
#import <Foundation/Foundation.h>
#include <Python.h>

// Keep the app's Dock identity while giving child scripts a real Python executable.
int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *resources = NSBundle.mainBundle.resourcePath;
        NSString *home = [resources stringByAppendingPathComponent:@"python"];
        NSString *python = [home stringByAppendingPathComponent:@"bin/python3"];
        NSString *entry = [resources stringByAppendingPathComponent:@"project/scripts/macos/launch.py"];
        PyConfig config;
        PyConfig_InitIsolatedConfig(&config);
        config.write_bytecode = 0;
        config.parse_argv = 0;
        PyStatus status = PyConfig_SetBytesArgv(&config, argc, argv);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&config, &config.home, home.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&config, &config.executable, python.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&config, &config.run_filename, entry.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = Py_InitializeFromConfig(&config);
        PyConfig_Clear(&config);
        if (PyStatus_Exception(status))
            Py_ExitStatusException(status);
        return Py_RunMain();
    }
}
