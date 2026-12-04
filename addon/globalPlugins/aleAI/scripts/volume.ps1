# 音量控制。返回 JSON，供插件读取。
#
# 为什么不用 keybd_event 发音量键：实测在这台机器上按了没反应（NVDA 的键盘钩子
# 会看到注入事件，外壳收不到），所以直接走 Windows Core Audio 接口，
# 而且设完立刻回读，保证工具返回的是“真实音量”，不是“我按了几下”。
#
# 参数：
#   -Action get | set | up | down | mute | unmute
#   -Value  0-100，仅 set 用
#   -Steps  连按几次，仅 up/down 用（每次 2%，和系统音量键一致）

param(
    [string]$Action = 'get',
    [int]$Value = -1,
    [int]$Steps = 1
)

$ErrorActionPreference = 'Stop'

$source = @'
using System;
using System.Runtime.InteropServices;

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
internal class MMDeviceEnumeratorComObject { }

[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IMMDeviceEnumerator
{
    int NotImpl1();
    int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
}

[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IMMDevice
{
    int Activate(ref Guid iid, int clsCtx, IntPtr activationParams,
        [MarshalAs(UnmanagedType.IUnknown)] out object aev);
}

// 顺序必须和设备上的虚表一致，写错一个槽位就会“参数不在预期范围”，
// 之前助手自己拼的 COM 就是这么错的。
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IAudioEndpointVolume
{
    int NotImpl1();
    int NotImpl2();
    int NotImpl3();
    int SetMasterVolumeLevel(float level, ref Guid ctx);
    int SetMasterVolumeLevelScalar(float level, ref Guid ctx);
    int GetMasterVolumeLevel(out float level);
    int GetMasterVolumeLevelScalar(out float level);
    int SetChannelVolumeLevel(uint ch, float level, ref Guid ctx);
    int SetChannelVolumeLevelScalar(uint ch, float level, ref Guid ctx);
    int GetChannelVolumeLevel(uint ch, out float level);
    int GetChannelVolumeLevelScalar(uint ch, out float level);
    int SetMute(bool mute, ref Guid ctx);
    int GetMute(out bool mute);
}

public class AleVolume
{
    private static IAudioEndpointVolume Endpoint()
    {
        var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
        IMMDevice device;
        int hr = enumerator.GetDefaultAudioEndpoint(0, 1, out device);
        if (hr != 0) throw new Exception("GetDefaultAudioEndpoint hr=0x" + hr.ToString("X"));
        Guid iid = typeof(IAudioEndpointVolume).GUID;
        object raw;
        hr = device.Activate(ref iid, 23, IntPtr.Zero, out raw);
        if (hr != 0) throw new Exception("Activate hr=0x" + hr.ToString("X"));
        return (IAudioEndpointVolume)raw;
    }

    public static int Level()
    {
        float level;
        int hr = Endpoint().GetMasterVolumeLevelScalar(out level);
        if (hr != 0) throw new Exception("GetMasterVolumeLevelScalar hr=0x" + hr.ToString("X"));
        return (int)Math.Round(level * 100);
    }

    public static bool Muted()
    {
        bool mute;
        Endpoint().GetMute(out mute);
        return mute;
    }

    public static void Set(int percent)
    {
        float target = Math.Max(0, Math.Min(100, percent)) / 100f;
        Guid ctx = Guid.Empty;
        int hr = Endpoint().SetMasterVolumeLevelScalar(target, ref ctx);
        if (hr != 0) throw new Exception("SetMasterVolumeLevelScalar hr=0x" + hr.ToString("X"));
    }

    public static void Mute(bool on)
    {
        Guid ctx = Guid.Empty;
        Endpoint().SetMute(on, ref ctx);
    }
}
'@

try {
    Add-Type -TypeDefinition $source -ErrorAction Stop
    $before = [AleVolume]::Level()
    $mutedBefore = [AleVolume]::Muted()

    switch ($Action.ToLower()) {
        'get' { }
        'set' {
            if ($Value -lt 0) { throw 'set 需要 -Value 0-100' }
            [AleVolume]::Set($Value)
        }
        'up' {
            $target = $before + (2 * [Math]::Max(1, $Steps))
            [AleVolume]::Set([Math]::Min(100, $target))
        }
        'down' {
            $target = $before - (2 * [Math]::Max(1, $Steps))
            [AleVolume]::Set([Math]::Max(0, $target))
        }
        'mute' { [AleVolume]::Mute($true) }
        'unmute' { [AleVolume]::Mute($false) }
        default { throw "不认识的 action：$Action" }
    }

    Start-Sleep -Milliseconds 120
    $after = [AleVolume]::Level()
    $mutedAfter = [AleVolume]::Muted()
    [pscustomobject]@{
        ok     = $true
        action = $Action.ToLower()
        before = $before
        level  = $after
        mute   = $mutedAfter
        was_muted = $mutedBefore
    } | ConvertTo-Json -Compress
} catch {
    [pscustomobject]@{
        ok    = $false
        error = $_.Exception.Message
    } | ConvertTo-Json -Compress
    exit 1
}
