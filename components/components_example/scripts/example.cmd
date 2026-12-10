@echo off
if not defined HWM_COMPONENT_ARGS_FILE (
    >&2 echo Missing component arguments file
    exit /b 1
)
type "%HWM_COMPONENT_ARGS_FILE%" || exit /b 1
echo(
echo CMD example completed
exit /b 0
