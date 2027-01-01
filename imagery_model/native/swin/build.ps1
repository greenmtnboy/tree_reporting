# Run from imagery_model in a 64-bit PowerShell process.
param([string]$Headers = "artifacts/swin/sdk", [string]$Out = "artifacts/swin")
$ErrorActionPreference = "Stop"
$source = "https://raw.githubusercontent.com/microsoft/onnxruntime/v1.24.4/include/onnxruntime/core"
$hashes = @{
    "providers/dml/dml_provider_factory.h" = "893ddb645545bddad8c3f24bb768e97651c9ce45ec22076b435439889e4228c8"
    "session/onnxruntime_c_api.h" = "9ed0d7054a4e74249467365b25b415d36f51a44a6349e2a994a1812e4723d1e2"
    "session/onnxruntime_cxx_api.h" = "5eb8809db561261210ffcafcf9823873f0603fd799542797b6b728bb3f75e5f6"
    "session/onnxruntime_cxx_inline.h" = "022f4559009a35b157bc05a1aae9a59a2603a17e535d9410a49d0f9187f18039"
    "session/onnxruntime_ep_c_api.h" = "e94ac3490697bdb107844fa9d403952ee7136134132a057eae5c1207b57ce352"
    "session/onnxruntime_float16.h" = "88b242845d25981633a0bbd1c148e273cf8bfb016ea3f57c4af41a06530f72b0"
}
New-Item -ItemType Directory -Force $Headers, $Out | Out-Null
foreach ($entry in $hashes.GetEnumerator()) {
    $header = Join-Path $Headers (Split-Path $entry.Key -Leaf)
    if (!(Test-Path -LiteralPath $header)) {
        Invoke-WebRequest -UseBasicParsing -Uri "$source/$($entry.Key)" -OutFile $header
    }
    if ((Get-FileHash -LiteralPath $header -Algorithm SHA256).Hash -ne $entry.Value) {
        throw "Unexpected ONNX Runtime header at $header"
    }
}

$vs = (Get-Item "C:/Program Files/Microsoft Visual Studio/2022/*/VC/Tools/MSVC/*" |
    Sort-Object Name -Descending | Select-Object -First 1).FullName
$sdk = "C:/Program Files (x86)/Windows Kits/10"
$version = (Get-ChildItem "$sdk/Include" -Directory | Sort-Object Name -Descending |
    Select-Object -First 1).Name
$include = $env:INCLUDE
$lib = $env:LIB
try {
    $env:INCLUDE = "$vs/include;$sdk/Include/$version/um;$sdk/Include/$version/shared;$sdk/Include/$version/ucrt;$sdk/Include/$version/winrt"
    $env:LIB = "$vs/lib/x64;$sdk/Lib/$version/um/x64;$sdk/Lib/$version/ucrt/x64"
    & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E attention -O3 `
        -Fo "$Out/attention.dxil" "$PSScriptRoot/attention.hlsl"
    if ($LASTEXITCODE) { throw "DXC failed" }
    & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E attention -O3 -DGRID=1 `
        -Fo "$Out/grid.dxil" "$PSScriptRoot/attention.hlsl"
    if ($LASTEXITCODE) { throw "Grid shader compilation failed" }
    foreach ($pass in 0, 1) {
        & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E proj -O3 "-DEXPAND=$pass" `
            -Fo "$Out/mlp$pass.dxil" "$PSScriptRoot/mlp.hlsl"
        if ($LASTEXITCODE) { throw "MLP shader compilation failed" }
    }
    & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E proj -O3 -DQKV=1 `
        -Fo "$Out/qkv.dxil" "$PSScriptRoot/mlp.hlsl"
    if ($LASTEXITCODE) { throw "QKV shader compilation failed" }
    & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E proj -O3 -DFUSED96=1 `
        -Fo "$Out/fused96.dxil" "$PSScriptRoot/mlp.hlsl"
    if ($LASTEXITCODE) { throw "Fused 96-channel MLP shader compilation failed" }
    foreach ($op in "qkv", "expand") {
        $qkv = [int]($op -eq "qkv")
        & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E proj -O3 -DWIDE384=1 "-DQKV=$qkv" `
            -Fo "$Out/${op}384.dxil" "$PSScriptRoot/mlp.hlsl"
        if ($LASTEXITCODE) { throw "384-channel $op shader compilation failed" }
    }
    foreach ($width in 96, 192, 384, 768) {
        & "$sdk/bin/$version/x64/dxc.exe" -HV 2018 -Wno-for-redefinition -T cs_6_0 -E normalizeRow -O3 "-DWIDTH=$width" `
            -Fo "$Out/norm$width.dxil" "$PSScriptRoot/norm.hlsl"
        if ($LASTEXITCODE) { throw "Layer norm compilation failed" }
    }
    & "$vs/bin/Hostx64/x64/cl.exe" /nologo /std:c++17 /O2 /EHsc /MD /LD "/I$Headers" "/Fo$Out/" `
        "$PSScriptRoot/runner.cpp" /link d3d12.lib dxgi.lib "/IMPLIB:$Out/swin.lib" "/OUT:$Out/swin.dll"
    if ($LASTEXITCODE) { throw "Build failed" }
} finally {
    $env:INCLUDE = $include
    $env:LIB = $lib
}
