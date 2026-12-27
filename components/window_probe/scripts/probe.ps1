$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class WindowProbeNative {
    [StructLayout(LayoutKind.Sequential)] public struct Point { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] public static extern IntPtr GetParent(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hwnd, StringBuilder text, int size);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hwnd, StringBuilder text, int size);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] public static extern int GetWindowLong(IntPtr hwnd, int index);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] public static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder path, ref int size);
    [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr handle);
}
'@

function Get-WindowInfo([IntPtr] $WindowHandle) {
    if ($WindowHandle -eq [IntPtr]::Zero) { throw '未找到目标窗口' }
    [uint32] $processId = 0
    if ([WindowProbeNative]::GetWindowThreadProcessId($WindowHandle, [ref] $processId) -eq 0) { throw '无法读取窗口进程' }
    $processHandle = [WindowProbeNative]::OpenProcess(0x1000, $false, $processId)
    if ($processHandle -eq [IntPtr]::Zero) { throw '无法读取目标进程，请尝试选择其他窗口' }
    try {
        $path = [System.Text.StringBuilder]::new(32768)
        $size = $path.Capacity
        if (-not [WindowProbeNative]::QueryFullProcessImageName($processHandle, 0, $path, [ref] $size)) { throw '无法读取目标进程名称' }
        $processName = [System.IO.Path]::GetFileName($path.ToString())
    } finally { [void] [WindowProbeNative]::CloseHandle($processHandle) }
    $className = [System.Text.StringBuilder]::new(256)
    if ([WindowProbeNative]::GetClassName($WindowHandle, $className, $className.Capacity) -eq 0) { throw '无法读取窗口类名' }
    $title = [System.Text.StringBuilder]::new(32768)
    [void] [WindowProbeNative]::GetWindowText($WindowHandle, $title, $title.Capacity)
    $rect = [WindowProbeNative+Rect]::new()
    if (-not [WindowProbeNative]::GetWindowRect($WindowHandle, [ref] $rect)) { throw '无法读取窗口位置' }
    $style = [BitConverter]::ToUInt32([BitConverter]::GetBytes([WindowProbeNative]::GetWindowLong($WindowHandle, -16)), 0)
    $exStyle = [BitConverter]::ToUInt32([BitConverter]::GetBytes([WindowProbeNative]::GetWindowLong($WindowHandle, -20)), 0)
    return [ordered]@{
        hwnd = $WindowHandle.ToInt64(); parent = [WindowProbeNative]::GetParent($WindowHandle).ToInt64()
        root = [WindowProbeNative]::GetAncestor($WindowHandle, 2).ToInt64(); pid = $processId
        process = $processName; class_name = $className.ToString(); title = $title.ToString()
        x = $rect.Left; y = $rect.Top; width = $rect.Right - $rect.Left; height = $rect.Bottom - $rect.Top
        style = $style; ex_style = $exStyle; topmost = [bool] ($exStyle -band 8); tool_window = [bool] ($exStyle -band 128)
    }
}

try {
    [void] [WindowProbeNative]::SetProcessDPIAware()
    $choice = [System.Windows.Forms.MessageBox]::Show('点击确定后，在 5 秒内将鼠标移到目标窗口的内容区域并保持不动', '窗口选取', 'OKCancel', 'Information')
    if ($choice -ne [System.Windows.Forms.DialogResult]::OK) { exit 0 }
    Start-Sleep -Seconds 5
    $point = [WindowProbeNative+Point]::new()
    if (-not [WindowProbeNative]::GetCursorPos([ref] $point)) { throw '无法读取鼠标位置' }
    $hitHandle = [WindowProbeNative]::WindowFromPoint($point)
    $rootHandle = [WindowProbeNative]::GetAncestor($hitHandle, 2)
    $hit = Get-WindowInfo $hitHandle
    $window = Get-WindowInfo $rootHandle
    $match = [ordered]@{}
    foreach ($key in @('process', 'class_name', 'title', 'width', 'height', 'topmost', 'tool_window')) { $match[$key] = $window[$key] }
    $result = [ordered]@{ hit = $hit; window = $window; version = 1; rules = @([ordered]@{ match = $match; enabled = $false }); enabled = $false }
    $dialog = [System.Windows.Forms.SaveFileDialog]::new()
    try {
        $dialog.Title = '保存窗口规则'
        $dialog.Filter = 'JSON 文件 (*.json)|*.json'
        $dialog.FileName = 'window_probe.json'
        if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
            $json = $result | ConvertTo-Json -Depth 8
            [System.IO.File]::WriteAllText($dialog.FileName, $json, [System.Text.UTF8Encoding]::new($false))
            [void] [System.Windows.Forms.MessageBox]::Show('窗口规则已导出', '窗口选取', 'OK', 'Information')
        }
    } finally { $dialog.Dispose() }
} catch {
    [void] [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '窗口选取失败', 'OK', 'Error')
    exit 1
}
