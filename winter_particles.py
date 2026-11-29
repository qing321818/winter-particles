#!/usr/bin/env python3
"""冬日粒子 · macOS Python 3.15 独立桌面程序。

运行：python3.15 winter_particles.py
首次运行安装 Python 依赖，首次开启摄像头下载手部定位模型。

空格    散开或汇聚粒子
C       打开或关闭摄像头
启动后是可 360° 旋转的爱心。按 C 打开摄像头，依次比出 3、2、1，再握拳显示 0。
到 0 后，用刚才握拳的手摊掌。粒子爆开，再沿螺旋从底部逐层长成圣诞树。
树长成后，再依次比出 3、2、1。粒子数字在树右边变换，最后聚成居中的「圣诞节快乐」。
渐变粒子祝福在烟花和星光中停留 5 秒，然后上移，圣诞树在祝福下方重新出现。
R       从头开始
摊掌移动：左右旋转、上下俯仰，散开的粒子也会跟随。
O       更换照片
F       切换全屏

渲染使用 OpenGL 和 GLSL。手势模型为 Google MediaPipe Hand Landmarker。
适用于 Apple 芯片 Mac。
"""

from array import array
import argparse
from bisect import bisect_right
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
import itertools
import math
import multiprocessing
import os
from pathlib import Path
import platform
import queue
import random
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import venv

RUNTIME_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261124/"
               "cpython-3.15.2%2B20261124-aarch64-apple-darwin-install_only.tar.gz")
RUNTIME_HASH = "ca5a25ce351817d7c6fcc7c2f2c327ec28c540f728d2a5c8b4e380ed92c68936"

APP_HOME = Path(os.environ.get(
    "WINTER_PARTICLES_HOME",
    Path.home() / "Library" / "Application Support" / "Winter Particles" / "Python 3.15",
)).expanduser().resolve()
PACKAGES = ("pygame-ce==2.5.8", "moderngl==5.13.0", "glcontext==3.1.0", "mediapipe==1.2.3")
MODEL = APP_HOME / "hand_landmarker.task"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/1/hand_landmarker.task")
MODEL_HASH = "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"
CAMERA_APP = "WinterCamera.app"
CAMERA_BUNDLE = APP_HOME / CAMERA_APP
CAMERA_HOST = CAMERA_BUNDLE / "Contents" / "MacOS" / "WinterCamera"
CAMERA_SOURCE = Path(__file__).resolve().parent / "camera"


def download_checked(url, destination, digest, seconds):
    result = subprocess.run(
        ["/usr/bin/curl", "--fail", "--location", "--silent", "--show-error",
         "--retry", "1", "--max-time", str(seconds), "--output", str(destination), url],
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError("下载失败，请检查网络。")
    with destination.open("rb") as data:
        if file_digest(data, "sha256").hexdigest() != digest:
            raise RuntimeError("下载文件校验失败。")


def exec_python(python):
    os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])


def ensure_stable_runtime():
    if sys.version_info.releaselevel == "final":
        return
    runtime = APP_HOME / "runtime-3.15.2"
    python = runtime / "bin" / "python3.15"
    if not python.is_file():
        print("检测到 Python 3.15 预览版，正在为本程序安装正式版 3.15.2…", flush=True)
        APP_HOME.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=APP_HOME) as workspace:
            archive = Path(workspace) / "python.tgz"
            download_checked(RUNTIME_URL, archive, RUNTIME_HASH, 180)
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(workspace, filter="data")
            try:
                (Path(workspace) / "python").rename(runtime)
            except OSError:
                if not python.is_file():
                    raise
    exec_python(python)


def ensure_dependencies():
    """Install the packages in an app-local virtual environment on first launch."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("请在 Apple 芯片 Mac 上用 arm64 Python 运行。")
    if sys.version_info[:2] != (3, 15):
        raise SystemExit("请使用 Python 3.15（python3.15 winter_particles.py）。")
    try:
        ensure_stable_runtime()
    except (OSError, RuntimeError, tarfile.TarError) as error:
        raise SystemExit(f"无法安装供程序使用的 Python 3.15.2。"
                         f"也可安装官方正式版后重试。{error}") from error
    environment = APP_HOME / ".venv"
    python = environment / "bin" / "python"
    stamp = environment / ".packages"
    signature = "\n".join(PACKAGES)
    if not python.is_file() or not stamp.is_file() or stamp.read_text() != signature:
        print("首次启动，正在安装桌面渲染和手势依赖…", flush=True)
        try:
            if not python.is_file():
                venv.EnvBuilder(with_pip=True).create(environment)
            subprocess.run(
                [str(python), "-m", "pip", "install", "--only-binary=:all:", *PACKAGES],
                check=True,
            )
            stamp.write_text(signature)
        except (OSError, subprocess.CalledProcessError) as error:
            raise SystemExit(f"依赖安装未完成，请联网后重试。{error}") from error
    if Path(sys.prefix).resolve() != environment.resolve():
        exec_python(python)


def prepare_camera_files():
    """Cache the hand model and build the native camera component on first use."""
    APP_HOME.mkdir(parents=True, exist_ok=True)
    if not MODEL.is_file() or sha256(MODEL.read_bytes()).hexdigest() != MODEL_HASH:
        print("首次开启摄像头，正在下载手势识别模型…", flush=True)
        with tempfile.TemporaryDirectory(dir=APP_HOME) as work:
            temp = Path(work) / MODEL.name
            adjacent = Path(__file__).resolve().with_name(MODEL.name)
            if adjacent.is_file() and sha256(adjacent.read_bytes()).hexdigest() == MODEL_HASH:
                shutil.copyfile(adjacent, temp)
            else:
                download_checked(MODEL_URL, temp, MODEL_HASH, 85)
            temp.replace(MODEL)
    if not CAMERA_HOST.is_file():
        build_camera_host()


def build_camera_host():
    print("首次开启摄像头，正在编译 macOS 摄像头组件…", flush=True)
    with tempfile.TemporaryDirectory(dir=APP_HOME) as work:
        workspace = Path(work)
        component = workspace / CAMERA_APP
        contents = component / "Contents"
        output = contents / "MacOS" / CAMERA_HOST.name
        output.parent.mkdir(parents=True)
        shutil.copyfile(CAMERA_SOURCE / "Info.plist", contents / "Info.plist")
        try:
            subprocess.run(
                ["/usr/bin/xcrun", "swiftc", "-O", "-swift-version", "5",
                 "-target", "arm64-apple-macos12.0",
                 "-module-cache-path", str(workspace / "module-cache"),
                 str(CAMERA_SOURCE / "camera_host.swift"), "-o", str(output)],
                check=True,
            )
        except subprocess.CalledProcessError as error:
            raise RuntimeError("无法编译摄像头组件。请运行 xcode-select --install 安装命令行工具。") from error
        try:
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(component)], check=True)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(component)], check=True)
        except subprocess.CalledProcessError as error:
            raise RuntimeError("macOS 摄像头组件签名或校验失败。") from error
        try:
            component.rename(CAMERA_BUNDLE)
        except OSError:
            if not CAMERA_HOST.is_file():
                raise


if __name__ == "__main__":
    ensure_dependencies()

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import moderngl as gl
import pygame as pg


# 粒子数据和手势判断

TREE_LAYERS = (560_000, 255_000, 105_000)
HEART_COUNT = 960_000
DIGIT_COUNT = 460_000
SKY_COUNT = 19_200
FIREWORK_COUNT = 35_700
HEART_ROTATION_SPEED = .39
TREE_BUILD_TIME = 6.2


def particle_fields():
    randomizer = random.Random(20261225)
    tau = math.tau
    fields = {}

    # Height, azimuth, radius, random seed, and spiral layer for each tree vertex.
    positions = array("f")
    for layer, count in enumerate(TREE_LAYERS):
        for _ in range(count):
            positions.extend((
                randomizer.random(),
                tau * randomizer.random(),
                randomizer.random(),
                randomizer.random(),
                layer,
            ))
    fields["tree"] = positions

    # Area-weighted triangles make the interiors of both lobes evenly populated.
    outline = []
    for index in range(385):
        angle = tau*index/384
        x = math.sin(angle)**3
        y = (13*math.cos(angle)-5*math.cos(2*angle)
             -2*math.cos(3*angle)-math.cos(4*angle))/16
        outline.append((x,y))
    wedges = list(zip(outline,outline[1:]))
    areas = list(itertools.accumulate(abs(x1*y2-y1*x2) for (x1,y1),(x2,y2) in wedges))
    interior_count = round(HEART_COUNT*.87)
    positions = array("f")
    for index in range(HEART_COUNT):
        wedge = min(bisect_right(areas,randomizer.random()*areas[-1]),len(wedges)-1)
        (x1,y1),(x2,y2) = wedges[wedge]
        t = randomizer.random()
        radial = randomizer.random()
        radius = math.sqrt(radial if index < interior_count else .81+.19*radial)
        x = (x1+(x2-x1)*t)*radius
        y = (y1+(y2-y1)*t)*radius
        depth = .88 * (1-radius**3.4)**.68
        z = depth * randomizer.uniform(-1,1)
        positions.extend((x*1.90,(y+.11)*1.90,z*1.90,randomizer.random(),1-radius))
    fields["heart"] = positions

    positions = array("f")
    for _ in range(SKY_COUNT):
        positions.extend((
            randomizer.uniform(-1, 1),
            randomizer.uniform(-1, 1),
            randomizer.random(),
            randomizer.random(),
        ))
    fields["sky"] = positions

    return fields


DIGIT_MORPH = .42
MIN_DIGIT_DURATION = .59
GLYPH_HEIGHT = 2.95
GREETING_TEXT = "圣诞节快乐"
GREETING_PARTICLE_COUNT = 110_000
GREETING_MORPH = .68
GREETING_HOLD = 5.0
GREETING_RETURN = 1.05
GREETING_FIREWORKS = (
    ((-.64,.50),.30,1.12,1.73,(.29,.64,1.0)),
    ((.65,.49),.84,1.06,3.46,(1.0,.27,.55)),
    ((-.54,-.47),1.36,.88,4.19,(1.0,.63,.24)),
    ((.56,-.50),1.98,1.03,8.12,(.27,.92,.69)),
    ((-.54,.51),2.73,.98,6.51,(.76,.38,1.0)),
    ((.62,.46),3.36,1.10,7.32,(1.0,.52,.27)),
    ((-.60,-.49),4.00,.95,9.20,(1.0,.37,.62)),
    ((.43,-.47),4.67,.81,10.7,(.43,.75,1.0)),
)
GREETING_SPARKLE_COLORS = ((.66,.77,1), (1,.71,.88), (1,.83,.57), (.61,1,.87))
SCREEN_MATRIX = struct.pack("16f",1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)


def heartbeat(time):
    phase = (time + .35) % 1.29
    return .122*math.exp(-((phase-.24)/.082)**2) + .083*math.exp(-((phase-.455)/.075)**2)


def digit_particles(digit,count):
    """Sample the filled face of a bold numeral with a shallow depth."""
    pg.font.init()
    paths = ("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
             "/System/Library/Fonts/Supplemental/Arial Black.ttf")
    path = next((item for item in paths if Path(item).is_file()),None)
    font = pg.font.Font(path,360)
    if path is None:
        font.set_bold(True)
    samples, _ = glyph_particles(str(digit),font,count,.11,.012,.21)
    return samples


def glyph_particles(text,font,count,baseline,jitter_amount,depth):
    face = font.render(text,True,(255,255,255))
    bounds = face.get_bounding_rect(min_alpha=120)
    mask = pg.mask.from_surface(face,120)
    solid = [(x,y) for y in range(bounds.top,bounds.bottom)
             for x in range(bounds.left,bounds.right) if mask.get_at((x,y))]
    unit = GLYPH_HEIGHT/bounds.height
    rng = random.Random(34261)
    choose = rng.choice
    jitter = rng.gauss
    unit_random = rng.random
    samples = array("f")
    for _ in range(count):
        x,y = choose(solid)
        x = (x+.5-bounds.centerx)*unit+jitter(0,jitter_amount)
        y = (bounds.centery-y-.5)*unit+baseline+jitter(0,jitter_amount)
        z = (unit_random()+unit_random()+unit_random()-1.5)*depth
        samples.extend((x,y,z))
    return samples,bounds.width*unit


def distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def joint_angle(a, b, c):
    u = (a[0] - b[0], a[1] - b[1])
    v = (c[0] - b[0], c[1] - b[1])
    length = math.hypot(*u) * math.hypot(*v)
    return (u[0] * v[0] + u[1] * v[1]) / length if length > 0.00001 else 0.0


@dataclass
class Hand:
    identity: int
    wrist: list
    state: str = "idle"
    pending: str = "idle"
    frames: int = 0
    missed: int = 0

    def recognize(self, points, counting=False):
        palm = max(distance(points[0], points[9]), distance(points[5], points[17]) * 0.91, 0.025)
        fingers = []
        folded = 0
        for base in (5, 9, 13, 17):
            start, middle, tip = points[base], points[base + 1], points[base + 3]
            straight = joint_angle(start, middle, tip)
            reach = distance(tip, points[0]) / max(distance(middle, points[0]), 0.01)
            fingers.append(straight < -.58 and reach > 1.13)
            folded += straight > -0.37 or reach < 1.05
        extended = sum(fingers)
        pinch = distance(points[4], points[8]) / palm
        thumb_reach = distance(points[4], points[5]) / palm
        next_state = "idle"
        if folded >= 3 and extended == 0 and thumb_reach < 0.82:
            next_state = "fist"
        elif pinch < (0.41 if self.state == "pinch" else 0.31):
            next_state = "pinch"
        elif extended == 4 and (thumb_reach > 0.31 or self.state == "open"):
            next_state = "open"
        if counting and next_state == "idle":
            thumb_up = thumb_reach > .64 and joint_angle(points[1],points[2],points[4]) < -.50
            index, middle, ring, little = fingers
            if index and middle and ring and not little:
                next_state = "count3"
            elif index and middle and not ring and not little:
                next_state = "count3" if thumb_up else "count2"
            elif index and not (middle or ring or little or thumb_up):
                next_state = "count1"
        if next_state != self.pending:
            self.frames = 0
            self.pending = next_state
        self.frames += 1
        event = None
        stable_frames = 3 if next_state == "open" or next_state.startswith("count") else 2
        if self.frames >= stable_frames and self.state != next_state:
            self.state = next_state
            if next_state != "idle":
                event = next_state
        pointer = [(points[4][axis] + points[8][axis]) / 2 for axis in (0, 1)]
        return {"id": self.identity, "state": self.state, "event": event,
                "pointer": pointer, "points": points, "pose": self.pending}


@dataclass
class HandTracker:
    hands: list = field(default_factory=list)
    next_identity: int = 0
    active_at: float = 0

    def update(self, detections, counting=False):
        self.active_at = time.monotonic()
        for hand in self.hands:
            hand.missed += 1
        pairs = {}
        if self.hands and detections:
            wrists = [points[0] for points in detections]
            count = min(len(self.hands), len(wrists))
            choices = (
                list(zip(previous, incoming))
                for previous in itertools.permutations(self.hands, count)
                for incoming in itertools.permutations(range(len(wrists)), count)
            )
            assignment = min(choices, key=lambda choice: sum(
                distance(hand.wrist, wrists[index]) for hand, index in choice))
            pairs = {index: hand for hand, index in assignment
                     if distance(hand.wrist, wrists[index]) < 0.34}

        result = []
        for index, points in enumerate(detections):
            hand = pairs.get(index)
            if hand is None:
                self.next_identity += 1
                hand = Hand(self.next_identity, points[0])
                self.hands.append(hand)
            elif hand.missed >= 3:
                hand.state = hand.pending = "idle"
                hand.frames = 0
            hand.wrist = points[0]
            hand.missed = 0
            result.append(hand.recognize(points, counting))
        self.hands = [hand for hand in self.hands if hand.missed <= 5]
        return result



# OpenGL 着色器

PARTICLE_PALETTE = """
vec3 glitter(float seed) {
    vec3 frost = mix(vec3(.19,.50,.98),vec3(.68,.94,1.0),fract(seed*71.0));
    vec3 gold = mix(vec3(1.0,.59,.16),vec3(1.0,.96,.64),fract(seed*29.3));
    vec3 mint = mix(vec3(.24,.62,.46),vec3(.63,.99,.78),fract(seed*53.1));
    return seed < .14 ? gold : seed < .27 ? mint : frost;
}
float glitterSize(float seed) {
    return 1.55 + 2.28*pow(fract(seed*93.71),4.0);
}
float glitterLight(float time, float seed) {
    return .060+.207*pow(.5+.5*sin(time*3.4+seed*171.0),4.0);
}
float treeRadius(float t) {
    return 1.89*pow(max(0.0,1.0-t),.88)+.052;
}
float helixAngle(float t) {
    return .85+35.8*t;
}
vec3 helixPoint(float t) {
    float r = treeRadius(t), theta = helixAngle(t);
    return vec3(r*cos(theta),-2.23+4.46*t,r*sin(theta));
}
vec3 pitchPosition(vec3 point, float pitch) {
    float c = cos(pitch), s = sin(pitch);
    point.yz = mat2(c,s,-s,c) * point.yz;
    return point;
}
vec3 scatteredPosition(vec3 salts, float time, float spread) {
    float spin = 6.283185*salts.x + time*.14 + (1.0-spread)*1.57;
    float polar = 2.0*salts.y-1.0;
    float radius = mix(2.7,7.10,sqrt(salts.z));
    float rim = sqrt(max(0.0,1.0-polar*polar));
    return radius * vec3(1.13*rim*cos(spin),.75*polar,rim*sin(spin));
}
"""

SCENE = """#version 330 core
layout(location=0) in vec4 aData;
layout(location=1) in float aLane;
layout(location=2) in vec4 aZero;
uniform mat4 uVP;
uniform float uTime, uAge, uSpread, uRotation, uDpr, uBeat, uOpacity, uZeroAngle;
uniform float uPitch, uHandYaw, uWrite, uBuildTime;
uniform int uMode, uFromZero;
out vec3 vColor;
out float vAlpha;
out float vShape;

float hash(float x) { return fract(sin(x * 112.731 + 4.17) * 43758.5453); }
mat2 turn(float a) { float s=sin(a), c=cos(a); return mat2(c,s,-s,c); }
vec3 away(float a, float r, float t) {
  float az = 6.283185 * hash(a+1.1) + t;
  float y = 2.0*hash(a+3.8)-1.0;
  float ring = sqrt(max(0.0, 1.0-y*y));
  return vec3(r*ring*cos(az), r*y*.67, r*ring*sin(az));
}

""" + PARTICLE_PALETTE + """
void main() {
  float seed = aData.w;
  float h = hash(seed+2.7);
  vec3 p;
  float size;
  float branchHeight = 0.0;
  bool forming = uFromZero == 1 && uWrite < 1.115;
  if (uMode == 0) {
    float layer = aLane;
    float u = aData.x;
    float angle = aData.y;
    float radial = mix(.17,1.0,pow(aData.z,.66));
    float flow = 0.0;
    if (layer >= 1.0) {
      float motion = .015+.008*hash(seed+4.6);
      float flowPhase = uFromZero == 1 ? max(0.0,uAge-uBuildTime) : uTime;
      u = fract(u+flowPhase*motion);
      angle = helixAngle(u) + (hash(seed+2.31)-.5)*(layer == 1.0 ? .42 : 1.65);
      radial = mix(layer == 1.0 ? .83 : .60,1.045,pow(aData.z,.55));
      flow = smoothstep(0.0,.028,u)*smoothstep(0.0,.055,1.0-u);
    } else {
      angle += .085*sin(u*38.0) + .05*sin(uTime*.7+seed);
    }
    branchHeight = u;
    float r = treeRadius(u)*radial;
    float y = -2.23 + 4.46*u + (hash(seed+6.0)-.5)*mix(.19,.04,u);
    p = vec3(r*cos(angle),y,r*sin(angle));
    float choice = hash(seed+35.7);
    vec3 grape = mix(vec3(.27,.075,.56),vec3(.69,.36,.83),hash(seed+8.6));
    vec3 pink = mix(vec3(.61,.15,.42),vec3(1.0,.56,.80),hash(seed+7.3));
    vec3 pearl = mix(vec3(.80,.71,.91),vec3(1.0,.96,1.0),hash(seed+10.5));
    vColor = layer == 1.0 ? mix(pearl,pink,choice*.54) : mix(grape,pink,choice);
    if (choice > .90) vColor = pearl;
    if (choice < .018) vColor = vec3(.91,.61,.28);
    float glint = pow(.5+.5*sin(uTime*(1.25+3.5*seed)+seed*59.0),5.0);
    size = mix(1.17,3.12,pow(hash(seed+12.0),5.7)) + .31*flow;
    if (h>.994) size += 2.4;
    vAlpha = (.022+.167*glint+.040*flow)*(.65+.35*hash(seed+.15));
  } else {
    p = aData.xyz;
    float r = length(p.xy);
    float noise = .013*sin(uTime*.9+seed*82.0);
    p.xy *= 1.0+uBeat+noise;
    p.z *= 1.0+uBeat*2.2;
    p.y += .12;
    vColor = mix(vec3(.14,.46,.97),vec3(.65,.91,1.0),
      clamp(.26+.61*hash(seed+5.6)+.11*r,0.0,1.0));
    size = 1.43 + 2.36*pow(hash(seed+8.43),5.0);
    if (h>.991) size += 2.5;
    float glint = pow(.5+.5*sin(uTime*(1.3+2.8*seed)+127.0*h),5.0);
    vAlpha = (.036 + .164*glint + .21*uBeat + .022*aLane)*(.72+.28*hash(seed+7.4));
  }
  float gathered = smoothstep(.05+.95*hash(seed+14.9),2.28+.84*h,uAge);
  float radius = mix(3.5,7.4,hash(seed+13.0));
  vec3 origin = away(seed,radius,.86*uAge);
  p.xz = turn(uRotation) * p.xz;
  float perspective = 1.0;
  float startup = mix(.28,1.0,gathered);
  if (forming) {
    vec3 prior = aZero.xyz;
    prior.xz = turn(uZeroAngle+uHandYaw) * prior.xz;
    vec3 shell = away(seed,mix(2.45,5.5,h),.42+uAge*.72+uHandYaw);
    float burst = 1.0-pow(1.0-smoothstep(0.0,.47,uAge),1.60);
    float burstAlpha = 1.0-smoothstep(.32,.91,uAge);
    float buildAlpha = smoothstep(0.0,.085,uWrite)*smoothstep(-.007,.079,uWrite-branchHeight);
    // The tip travels one continuous path. Particles above it have zero tree opacity.
    vec3 wake = helixPoint(min(uWrite,branchHeight));
    wake.xz = turn(uRotation)*wake.xz;
    p = mix(wake,p,smoothstep(0.0,.11,uWrite-branchHeight));
    float alpha = burstAlpha*(.057+.076*hash(aZero.w+6.7));
    float visibility = alpha+vAlpha*buildAlpha;
    float buildWeight = vAlpha*buildAlpha/max(.0001,visibility);
    p = mix(mix(prior,shell,burst),p,buildWeight);
    vColor = mix(vec3(.47,.82,1.0),vColor,buildWeight);
    size = mix(1.14+.91*pow(hash(aZero.w+2.3),6.0),size,buildWeight);
    vAlpha = visibility;
    perspective = buildWeight;
    startup = 1.0;
  } else {
    p = mix(origin,p,gathered);
  }
  if (uSpread > .002) {
    vec3 cloud = scatteredPosition(
        vec3(hash(seed+27.69),hash(seed+39.2),hash(seed+31.6)),uTime,uSpread);
    cloud.xz = turn(uHandYaw) * cloud.xz;
    p = mix(p,cloud,uSpread);
    size += uSpread*(.38+1.0*pow(h,11.0));
    vAlpha = mix(vAlpha,.14+.45*pow(h,10.0),uSpread);
  }
  gl_Position = uVP * vec4(pitchPosition(p,uPitch),1);
  gl_PointSize = max(1.0,size*uDpr*mix(1.0,clamp(9.8/gl_Position.w,.68,1.65),perspective));
  vAlpha *= uOpacity * startup;
  vShape = 0.0;
}
"""

COUNT_PARTICLES = """#version 330 core
in vec3 aStart;
in vec4 aEnd;
uniform mat4 uVP;
uniform float uTime, uMorph, uDpr, uPreviousAngle, uAngle, uStartBeat, uStartPitch, uSpread;
uniform int uFirst,uDigit;
out vec3 vColor;
out float vAlpha;
out float vShape;
""" + PARTICLE_PALETTE + """
float scatterHash(float x) {
    return fract(sin(x*112.731 + 4.17)*43758.5453);
}
vec3 countTint(int digit,float variation) {
    if (digit == 3) return mix(vec3(.91,.52,.33),vec3(1.0,.76,.56),variation);
    if (digit == 2) return mix(vec3(.91,.25,.43),vec3(1.0,.60,.73),variation);
    if (digit == 1) return mix(vec3(.48,.30,.85),vec3(.77,.61,1.0),variation);
    return mix(vec3(.24,.63,.91),vec3(.60,.91,1.0),variation);
}
vec3 rotateY(vec3 xyz,float angle) {
    float c = cos(angle), s = sin(angle);
    xyz.xz = mat2(c,s,-s,c) * xyz.xz;
    return xyz;
}
void main(){
    float seed = aEnd.w;
    float w = smoothstep(.12*seed,.74+.25*seed,uMorph);
    float wave = sin(3.14159*w);
    vec3 start = aStart;
    if (uFirst == 1) {
        start.xy *= 1.0+uStartBeat;
        start.z *= 1.0+uStartBeat*2.2;
        start.y += .12;
    }
    start = pitchPosition(rotateY(start,uPreviousAngle),uFirst == 1 ? uStartPitch : 0.0);
    vec3 p = mix(start,rotateY(aEnd.xyz,uAngle),w);
    p.x += wave * (.39*sin(seed*67.0) + .19*p.y);
    p.y += wave * .38*cos(seed*87.0);
    p.z += wave * .77*sin(seed*39.0);
    if (uSpread > .002) {
        p = mix(p,scatteredPosition(
            vec3(scatterHash(seed+27.69),scatterHash(seed+39.2),scatterHash(seed+31.6)),
            uTime,uSpread),uSpread);
    }
    gl_Position = uVP*vec4(p,1.0);
    float grain = scatterHash(seed+3.64);
    float twinkle = pow(.5+.5*sin(uTime*2.35+seed*109.0),4.0);
    gl_PointSize = max(1.0,(1.14+1.32*pow(grain,6.0)+.53*uSpread)*uDpr);
    float tone = scatterHash(seed+8.17);
    vColor = mix(countTint(min(3,uDigit+1),tone),countTint(uDigit,tone),w);
    float light = mix(.039+.138*grain+.125*twinkle,.135+.19*pow(seed,8.0),uSpread);
    vShape = 1.0;
    vAlpha = light * (uFirst == 1 ? smoothstep(0.0,.28,uMorph) : 1.0);
}
"""

GREETING_PARTICLES = """#version 330 core
in vec3 aStart;
in vec4 aEnd;
uniform vec2 uPixelsToClip;
uniform vec3 uStartLayout, uEndLayout, uStartTint, uEndTint;
uniform float uTime, uMorph, uDpr, uOpacity, uGreetingWidth;
out vec3 vColor;
out float vAlpha;
out float vShape;

vec2 place(vec2 point, vec3 placement) {
    return placement.xy + point * placement.z;
}

vec3 greetingGradient(vec2 point,float seed) {
    float x = point.x/uGreetingWidth+.5;
    x += .050*sin(point.y*1.45-uTime*.95) + .031*(seed-.5);
    vec3 rose = vec3(1.0,.27,.53);
    vec3 gold = vec3(1.0,.74,.28);
    vec3 mint = vec3(.26,1.0,.64);
    vec3 ice = vec3(.25,.64,1.0);
    vec3 lilac = vec3(.77,.39,1.0);
    vec3 tint = mix(rose,gold,smoothstep(.04,.28,x));
    tint = mix(tint,mint,smoothstep(.27,.51,x));
    tint = mix(tint,ice,smoothstep(.47,.73,x));
    return mix(tint,lilac,smoothstep(.70,.99,x));
}

void main() {
    float seed = aEnd.w;
    float w = smoothstep(.13*seed,.78+.22*seed,uMorph);
    float wave = sin(3.14159*w);
    vec2 start = place(aStart.xy,uStartLayout);
    vec2 end = place(aEnd.xy,uEndLayout);
    vec2 drift = vec2(sin(seed*137.2),cos(seed*97.1));
    vec2 p = mix(start,end,w) + wave*drift*(.48+.45*seed)*uEndLayout.z;
    p += drift * mix(aStart.z,aEnd.z,w) * wave * uEndLayout.z;
    gl_Position = vec4(p*uPixelsToClip,0.0,1.0);
    float grain = fract(seed*771.37);
    float twinkle = pow(.5+.5*sin(uTime*2.6+seed*281.0),5.0);
    gl_PointSize = max(1.24,(1.55+1.63*pow(grain,8.0))*uDpr);
    bool greeting = uGreetingWidth > 0.0;
    vec3 tint = greeting ? greetingGradient(aEnd.xy,seed) : uEndTint;
    float highlight = grain*(greeting ? .32 : .62);
    vColor = mix(mix(uStartTint,tint,w),vec3(1.0,.98,.93),highlight);
    vAlpha = (.11+.18*grain+.22*twinkle) * uOpacity * (greeting ? 1.15 : 1.0);
    vShape = 1.0;
}
"""

TREE_ACCENTS = """#version 330 core
in vec4 aData;
uniform mat4 uVP;
uniform float uTime,uDpr,uRotation,uPitch,uOpacity,uWrite;
uniform int uGround;
out vec3 vColor;
out float vAlpha;
out float vShape;
""" + PARTICLE_PALETTE + """
void main() {
    float t = aData.x, n = aData.y, seed = aData.z, q = aData.w;
    float twinkle = pow(.5+.5*sin(3.1*uTime+seed*173.0),4.0);
    vec3 p;
    if (uGround == 1) {
        float ring = floor(t*9.0);
        float az = 6.283185*n + (.092+.011*ring)*uTime;
        float radius = .72+ring*.88 + .055*sin(az*5.0+ring*.93);
        radius += (seed-.5)*mix(.23,.48,q) + (q-.5)*.115;
        if (q > .89) radius += .56*sin(n*29.0 + ring*.7)*(q-.89)/.11;
        float arch = .040*sin(az*3.0+ring*.51) + .052*(seed-.5);
        p = vec3(radius*cos(az),-2.53+arch+.009*ring,radius*sin(az)*.88);
        float warm = 1.0-smoothstep(0.0,2.4,ring);
        vec3 violet = mix(vec3(.53,.21,.86),vec3(1.0,.62,.93),q);
        vColor = mix(violet,vec3(1.0,.73,.41),warm*.78);
        float current = .74+.26*sin(az*2.3-uTime*1.7+ring*.57);
        float knot = pow(.5+.5*cos(az*3.0-.9*uTime+ring*1.63),12.0);
        vAlpha = uOpacity*(.118+.29*twinkle+.12*knot)*current*(1.02-.037*ring);
        gl_Position = uVP*vec4(p,1.0);
        gl_PointSize = uDpr*(1.54+2.60*pow(q,8.0))*clamp(10.8/gl_Position.w,.56,1.49);
        vShape = q>.998 ? 2.0 : 0.0;
    } else {
        float passed = uWrite-t;
        float written = smoothstep(0.0,.046,passed);
        float radius = treeRadius(t)*mix(.927,1.082,q);
        float angle = helixAngle(t) + uRotation + .21*(n-.5);
        p = vec3(radius*cos(angle),-2.23+4.46*t+.09*(seed-.5),radius*sin(angle));
        p = pitchPosition(p,uPitch);
        float head = exp(-pow(passed*35.0,2.0))*(1.0-smoothstep(1.0,1.095,uWrite));
        vColor = mix(vec3(.80,.69,.93),vec3(1.0,.985,1.0),q);
        vAlpha = uOpacity*written*(.075+.31*twinkle+.085*head)*(1.23-.28*t);
        gl_Position = uVP*vec4(p,1.0);
        gl_PointSize = uDpr*(1.06+2.34*pow(q,7.0)+.6*head);
        vShape = q>.997 ? 2.0 : 1.0;
    }
}
"""


SKY = """#version 330 core
layout(location=0) in vec4 aData;
uniform float uTime, uDpr, uAspect, uSnow, uOpacity;
out vec3 vColor;
out float vAlpha;
out float vShape;
void main() {
  vec2 drift = vec2(.015*sin(uTime*.13+aData.z*23.0), .018*cos(uTime*.17+aData.w*18.0));
  float flake = pow(aData.z,23.0);
  vec2 p = aData.xy + drift;
  p.y = mod(p.y+1.0-uTime*(.006+.046*flake)*uSnow,2.04)-1.02;
  gl_Position = vec4(p,0.0,1.0);
  float twinkle = pow(.5+.5*sin(uTime*(.43+1.0*aData.w)+aData.z*71.0),3.0);
  gl_PointSize = uDpr*(1.02+2.15*pow(aData.z,8.0)+7.2*flake*uSnow)*clamp(uAspect,.76,1.0);
  vColor = mix(vec3(.85,.84,1.0),vec3(1.0),aData.w);
  vAlpha = uOpacity*mix(.063+.19*twinkle,.027+.19*twinkle+.43*flake,uSnow);
  vShape = 0.0;
}
"""

POINTS = """#version 330 core
in vec3 vColor;
in float vAlpha;
in float vShape;
out vec4 outColor;
void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  float r = length(p);
  if (r>=1.0) discard;
  float core = exp(-r*r*5.9)*(1.0-smoothstep(.66,1.0,r));
  if (vShape > 1.5) {
    float spikes = exp(-min(abs(p.x),abs(p.y))*47.0)*exp(-r*3.4);
    float diag = exp(-min(abs(p.x+p.y),abs(p.x-p.y))*75.0)*exp(-r*5.2);
    core = (exp(-r*r*61.0) + .69*spikes + .31*diag + .15*exp(-r*3.0))*(1.0-r);
  } else if (vShape > .5) {
    core = exp(-r*r*9.5)*(1.0-smoothstep(.61,1.0,r));
  }
  outColor = vec4(vColor * vAlpha * core, 1.0);
}
"""

FIREWORKS = """#version 330 core
layout(location=0) in vec4 aData;
layout(location=1) in float aIndex;
uniform float uTime, uDpr, uAspect;
uniform vec2 uCenter, uLetters;
uniform vec3 uTint;
uniform float uScale, uSeed, uOpacity;
out vec3 vColor;
out float vAlpha;
out float vShape;

float hash(float x) { return fract(sin(x * 112.731 + 4.17) * 43758.5453); }
mat2 turn(float a) { float s=sin(a), c=cos(a); return mat2(c,s,-s,c); }
vec3 away(float a, float r, float t) {
  float az = 6.283185 * hash(a+1.1) + t;
  float y = 2.0*hash(a+3.8)-1.0;
  float ring = sqrt(max(0.0, 1.0-y*y));
  return vec3(r*ring*cos(az), r*y*.67, r*ring*sin(az));
}

void main() {
  float i = aIndex;
  float ray = floor(i/7.0);
  float tail = mod(i,7.0);
  float theta = 6.283185 * hash(ray*.51+uSeed*3.1);
  float angle = theta+.094*(aData.x-.5);
  float speed = .19+.93*pow(hash(ray*.72+uSeed),.41);
  float time = uTime-tail*.028;
  float span = max(0.0,time);
  float expansion = (1.0-exp(-span*1.72))*speed;
  vec2 p = vec2(cos(angle),sin(angle)) * expansion*.365;
  p.y -= .042*span*span;
  float fade = max(0.0,1.0-span/(1.45+1.55*aData.y));
  float sparkle = .62+.38*sin(aData.x*91.0+32.0*span);
  vColor = mix(vec3(.99,.46,.10),vec3(1.0,.86,.44),pow(aData.z,.56));
  vAlpha = .69*pow(fade,1.50)*sparkle*(1.0-tail*.078)*smoothstep(0.0,.075,span);
  if (uTime < 0.0 && uTime > -.65 && i < 39.0) {
    p = vec2(-.077,.47*(uTime-.0021*i));
    p.x *= -uTime;
    vAlpha = .91*(1.0-i/41.0);
  }
  p.x /= uAspect;
  gl_Position = vec4(uCenter+p*uScale,0.0,1.0);
  gl_PointSize = uDpr*(1.34+2.55*pow(aData.w,3.0))*(1.0-.065*tail);
  vShape = 0.0;
  if (tail == 0.0) {
    gl_PointSize *= 1.18;
    vAlpha *= 1.26;
  }
  if (i == 0.0 && uTime >= 0.0) {
    gl_Position = vec4(uCenter,0.0,1.0);
    gl_PointSize = uDpr*(19.0 + 20.0*span);
    vColor = vec3(1.0,.76,.34);
    vAlpha = 1.3*exp(-15.0*span);
    vShape = 2.0;
  }
  if (uLetters.x > 0.0) {
    float variation = i == 0.0 ? .85 : pow(aData.z,.56);
    vColor = mix(uTint,vec3(1.0,.96,.89),.68*variation);
    float across = 1.0-smoothstep(uLetters.x*.78,uLetters.x+.14,abs(gl_Position.x));
    float band = 1.0-smoothstep(.14,.30,abs(gl_Position.y-uLetters.y));
    vAlpha *= 1.0-.88*across*band;
  }
  vAlpha *= uOpacity;
}
"""

MARKERS = """#version 330 core
layout(location=0) in vec4 aPosition;
layout(location=1) in vec4 aColor;
layout(location=2) in float aShape;
uniform mat4 uVP;
uniform float uDpr;
out vec3 vColor;
out float vAlpha;
out float vShape;
void main() {
  gl_Position = uVP * vec4(aPosition.xyz,1);
  gl_PointSize = aPosition.w * uDpr;
  vColor = aColor.xyz;
  vAlpha = aColor.w;
  vShape = aShape;
}
"""

STARVERTEX = """#version 330 core
layout(location=0) in vec3 aPosition;
layout(location=1) in vec3 aColor;
uniform mat4 uModel, uVP;
out vec3 vColor;
void main() {
  gl_Position = uVP * uModel * vec4(aPosition,1);
  vColor = aColor;
}
"""

STARFRAGMENT = """#version 330 core
in vec3 vColor;
uniform float uOpacity;
out vec4 outColor;
void main(){ outColor = vec4(vColor,uOpacity); }
"""

DECOR_VERTEX = """#version 330 core
in vec3 aPosition;
in vec3 aNormal;
in vec2 aUV;
uniform mat4 uModel,uVP;
out vec3 vNormal;
out vec2 vUV;
void main() {
    vNormal = normalize(mat3(uModel)*aNormal);
    vUV = aUV;
    gl_Position = uVP*uModel*vec4(aPosition,1.0);
}
"""

DECOR_FRAGMENT = """#version 330 core
in vec3 vNormal;
in vec2 vUV;
uniform vec3 uTint;
uniform float uOpacity;
uniform int uStyle;
out vec4 outColor;
void main() {
    vec3 normal = normalize(vNormal);
    if (!gl_FrontFacing) normal *= -1.0;
    vec3 light = normalize(vec3(-.45,.75,.58));
    float diffuse = max(0.0,dot(light,normal));
    vec3 halfway = normalize(light+vec3(0,0,1));
    float shine = pow(max(0.0,dot(halfway,normal)),25.0);
    vec3 color = uTint;
    if (uStyle == 0) {
        float equator = abs(vUV.y-.50);
        float band = 1.0-smoothstep(.031,.045,equator);
        color = mix(color,vec3(.97,.75,.32),band*.82);
    } else if (uStyle == 1) {
        float stripe = smoothstep(.31,.58,fract(vUV.y*5.0+vUV.x));
        color = mix(uTint,vec3(.99,.92,.86),stripe);
    } else {
        float cut = .65 + .35 * smoothstep(.07,.99,fract(6.0*vUV.x));
        color *= cut;
        shine += .26*pow(max(0.0,normal.z),3.0);
    }
    vec3 lit = color*(.47+.52*diffuse)+vec3(1.0,.92,.79)*shine*.75;
    outColor = vec4(lit,uOpacity);
}
"""

ICEVERTEX = """#version 330 core
layout(location=0) in vec3 aPosition;
layout(location=1) in vec2 aUV;
layout(location=2) in float aFace;
uniform mat4 uModel,uVP;
out vec2 vUV;
flat out float vFace;
void main(){ vUV = aUV; vFace = aFace; gl_Position = uVP * uModel * vec4(aPosition,1); }
"""

ICEFRAGMENT = """#version 330 core
in vec2 vUV;
flat in float vFace;
uniform float uOpacity, uTime;
uniform int uExpression;
out vec4 outColor;
float disc(vec2 uv, vec2 p, vec2 size) {
  return 1.0-smoothstep(.88,1.03,length((uv-p)/size));
}
float smile(vec2 uv, vec2 p, float width, float bend, float thickness) {
  vec2 d=uv-p;
  return (1.0-smoothstep(thickness,thickness+.011,abs(d.y-bend*d.x*d.x)))
        *(1.0-smoothstep(width-.013,width,abs(d.x)));
}
void main(){
  vec2 uv=vUV;
  vec2 nearEdge=min(uv,1.0-uv);
  float edge=min(nearEdge.x,nearEdge.y);
  float bevel = 1.0-smoothstep(.010,.032,edge);
  float glow=exp(-edge*13.0);
  float sheen = exp(-abs(uv.x+uv.y*1.75-1.58)*7.5);
  float grain = fract(sin(dot(floor(uv*104.0),vec2(12.9898,78.233)))*43758.5453);
  float crack = (1.0-smoothstep(.003,.016,abs(uv.x + .58*uv.y - 1.02 + .017*sin(uv.y*34.0))))
      * smoothstep(.63,.88,uv.x)*smoothstep(.06,.18,uv.y)*.16;
  float bottom = pow(1.0-uv.y,3.0);
  vec3 ice = vec3(.075,.23,.38) + vec3(.13,.35,.54)*glow
      + vec3(.10,.24,.34)*sheen + grain*.045 + crack;
  float light = (vFace==2.0 ? .36 : vFace==0.0 ? .14 : .04);
  ice += vec3(.17,.34,.44)*light + vec3(.12,.44,.63)*bottom
        + vec3(.40,.76,.94)*bevel;
  float alpha = .28 + .27*glow + .30*bevel + .24*bottom + light;
  if (vFace == 0.0) {
    float blink = abs(sin(uTime*.54+float(uExpression)*1.3));
    float open = .10+.90*smoothstep(.008,.107,blink);
    float eyes = 0.0;
    float shine = 0.0;
    for (int eye=0; eye<2; ++eye) {
      float x = .32+.36*float(eye);
      float y = .57;
      if ((uExpression==1 && eye==0) || uExpression==3) {
        eyes += smile(uv,vec2(x,y+.035),.076,-7.4,.013);
      } else {
        eyes += disc(uv,vec2(x,y),vec2(.052,.070*open+.010));
        shine += disc(uv,vec2(x-.013,y+.026),vec2(.019,.023*open))*smoothstep(.25,.8,open);
      }
    }
    float blush = disc(uv,vec2(.208,.45),vec2(.083,.043)) + disc(uv,vec2(.792,.45),vec2(.083,.043));
    float mouth = uExpression==2 ? disc(uv,vec2(.50,.405),vec2(.046,.051))
                                 : smile(uv,vec2(.50,.399),.080,6.3,.015);
    ice = mix(ice,vec3(.82,.57,.68),blush*.58);
    ice = mix(ice,vec3(.017,.041,.076),min(1.0,eyes+mouth)*.94);
    ice = mix(ice,vec3(.91,.98,1.0),min(1.0,shine)*.94);
    alpha = max(alpha,.82*max(blush,min(1.0,eyes+mouth)));
  }
  outColor=vec4(ice,clamp(alpha,0.0,.92)*uOpacity);
}
"""

SCREEN = """#version 330 core
out vec2 vUV;
void main() {
  vec2 xy=vec2(float((gl_VertexID << 1) & 2),float(gl_VertexID & 2));
  vUV = xy;
  gl_Position=vec4(2.0*xy-1.0,0.0,1.0);
}
"""

BLOOMPASS = """#version 330 core
in vec2 vUV;
uniform sampler2D uImage;
uniform vec2 uStep;
uniform int uExtract;
out vec4 outColor;
void main(){
  vec3 value = texture(uImage,vUV).rgb*.227027;
  value += .316216*(texture(uImage,vUV+uStep*1.384615).rgb+texture(uImage,vUV-uStep*1.384615).rgb);
  value += .070270*(texture(uImage,vUV+uStep*3.230769).rgb+texture(uImage,vUV-uStep*3.230769).rgb);
  if(uExtract==1) value *= smoothstep(.055,.29,max(max(value.r,value.g),value.b));
  outColor=vec4(value,1.0);
}
"""

COMPOSITE = """#version 330 core
in vec2 vUV;
uniform sampler2D uImage,uBloom,uHaze;
uniform vec2 uStar;
uniform float uAspect,uStarPower,uCounting,uCelebration;
out vec4 outColor;
void main(){
  vec3 sharp=texture(uImage,vUV).rgb;
  vec3 bloom=texture(uBloom,vUV).rgb;
  vec3 haze;
  haze.r=texture(uHaze,vUV+vec2(.0015,0)).r;
  haze.g=texture(uHaze,vUV).g;
  haze.b=texture(uHaze,vUV-vec2(.0017,0)).b;
  vec2 d=(vUV-uStar)*vec2(uAspect,1.0);
  float glow=.056*exp(-30.0*length(d));
  float pillar=.022*exp(-27.0*abs(d.y))*exp(-92.0*abs(d.x));
  vec3 beams=vec3(
    exp(-780.0*abs(d.y+.034*d.x)),
    exp(-720.0*abs(d.y+.012*d.x)),
    exp(-650.0*abs(d.y-.016*d.x))
  )*exp(-5.8*abs(d.x));
  vec3 starLight=(glow+pillar)*vec3(1.0,.88,.86)+beams*vec3(.029,.025,.031);
  vec3 rgb=sharp + mix(.66,.10,uCounting)*bloom + mix(1.49,.19,uCounting)*haze + starLight*uStarPower;
  vec2 sky = vec2(min(uAspect,1.45),1.0);
  vec2 upper = (vUV-vec2(.12,.84))*sky;
  vec2 lower = (vUV-vec2(.89,.17))*sky;
  vec3 twilight = vec3(.024,.009,.062)*exp(-10.0*dot(upper,upper))
                + vec3(.008,.023,.048)*exp(-10.5*dot(lower,lower));
  rgb += twilight*uCelebration;
  rgb=1.0-exp(-rgb*1.45);
  outColor=vec4(min(vec3(1.0),pow(rgb,vec3(.91))),1.0);
}
"""



# 场景渲染

@dataclass(frozen=True)
class Ornament:
    name: str
    position: tuple
    color: tuple


ORNAMENTS = (
    Ornament("雪松之间", (-.48, .66, .45), (1, .80, .40)),
    Ornament("月光雪原", (.29, 1.09, .38), (.59, .95, 1)),
    Ornament("冬日极光", (.36, -.04, .84), (.69, 1, .83)),
    Ornament("远山灯火", (-.84, -.69, .79), (1, .62, .41)),
    Ornament("松林暮色", (1, -1.17, .90), (1, .85, .54)),
    Ornament("落雪时分", (-.38, -1.55, 1.43), (.70, .88, 1)),
)

DECOR_COLORS = (
    (.97,.16,.28), (1,.64,.22), (.24,.89,.65),
    (.67,.37,1), (1,.40,.63), (.32,.71,1),
)


def holiday_decorations():
    """Place glass balls, striped canes, and crystals around the tree."""
    for index in range(27):
        h = .08 + .79*(index//5)/5 + .015*(index%3)
        angle = index*2.399963 + (index//5)*.36
        style = 1 if index % 5 == 2 else 2 if index % 5 == 4 else 0
        tint = DECOR_COLORS[(index+2*(index//5))%len(DECOR_COLORS)] if style != 1 else (.88,.07,.16)
        size = (.114 if style==0 else .18 if style==1 else .150)*(1.14-.42*h)
        yield h,angle,style,tint,size


CUBES = (
    (-1.80, -2.47, .39, .64, .40),
    (-.94, -2.44, .78, .70, -.16),
    (.94, -2.45, .82, .68, .17),
    (1.78, -2.48, .41, .62, -.37),
)


def clamp(value, low, high):
    return max(low, min(high, value))


def smooth(low, high, value):
    t = clamp((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def pitch_position(point,pitch):
    x,y,z = point
    c,s = math.cos(pitch),math.sin(pitch)
    return x,c*y-s*z,s*y+c*z


def rotation_model(x,y,z,scale,angle,pitch=0.0):
    c,s = math.cos(angle)*scale,math.sin(angle)*scale
    return (*pitch_position((c,0,s),pitch),0,
            *pitch_position((0,scale,0),pitch),0,
            *pitch_position((-s,0,c),pitch),0,
            x,y,z,1)


def camera_matrix(aspect):
    z = max(12.55, 8.45 / aspect)
    center = -.16 if aspect < .85 else -.45
    tilt = math.atan2(1.01, z)
    c, s = math.cos(tilt), math.sin(tilt)
    eye_y = center + 1.01
    view = (1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, -c*eye_y+s*z, -s*eye_y-c*z, 1)
    f = 1 / math.tan(math.radians(39) / 2)
    near, far = .1, 70
    depth = 1 / (near - far)
    projection = (f/aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (near+far)*depth, -1,
                  0, 0, 2*far*near*depth, 0)
    return tuple(sum(projection[k*4+row] * view[col*4+k] for k in range(4))
                 for col in range(4) for row in range(4))


def project(matrix, point, size):
    x, y, z = point
    w = matrix[3] * x + matrix[7] * y + matrix[11] * z + matrix[15]
    return ((.5 + .5 * (matrix[0]*x + matrix[4]*y + matrix[8]*z + matrix[12])/w) * size[0],
            (.5 - .5 * (matrix[1]*x + matrix[5]*y + matrix[9]*z + matrix[13])/w) * size[1])


def place_camera(matrix,scale,x,y):
    """Scale and translate the projected tree while preserving perspective."""
    return tuple(value for a,b,c,w in zip(matrix[0::4],matrix[1::4],matrix[2::4],matrix[3::4])
                 for value in (scale*a+x*w,scale*b+y*w,c,w))


def star_vertices():
    palette = ((1, .93, .60), (1, .60, .13), (1, .81, .36), (1, .70, .23), (1, .87, .47))
    outline = []
    for i in range(10):
        radius = .204 if i % 2 else .45
        angle = math.pi / 2 - i * math.tau / 10
        outline.append((math.cos(angle)*radius, math.sin(angle)*radius, 0))
    vertices = array("f")
    for i, point in enumerate(outline):
        red, green, blue = palette[(i + 2) % len(palette)]
        vertices.extend((0, 0, .135, 1, 1, .79, *point, red, green, blue,
                         *outline[(i+1) % 10], red, green*.86, blue*.86))
    return vertices


def holiday_mesh(style):
    """Generate a round bauble, a swept candy cane, or a faceted crystal."""
    rings, sides = ((15,24),(22,12),(4,6))[style]

    def sample(row,col):
        u,v = col/sides,row/rings
        angle = math.tau*u
        ca,sa = math.cos(angle),math.sin(angle)
        if style == 0:
            axis = math.pi*v
            normal = (math.sin(axis)*ca,-math.cos(axis),math.sin(axis)*sa)
            position = normal
        elif style == 1:
            if v <= .58:
                x,y = -.30,-1.24+2.0*v/.58
                tangent = (0,1)
            else:
                arc = math.pi*(v-.58)/.42
                x,y = .17-.47*math.cos(arc),.76+.47*math.sin(arc)
                tangent = (math.sin(arc),math.cos(arc))
            normal = (-tangent[1]*ca,tangent[0]*ca,sa)
            position = (x+.20*normal[0],y+.20*normal[1],.20*normal[2])
        else:
            y,r = ((-1.28,0),(-.30,.59),(.15,1),(.70,.53),(1.13,0))[row]
            position = (r*ca,y,r*sa)
            normal = (ca,.58 if row>2 else -.51,sa)
        return (*position,*normal,u,v)

    vertices = array("f")
    for row in range(rings):
        for col in range(sides):
            a,b = sample(row,col),sample(row,col+1)
            c,d = sample(row+1,col),sample(row+1,col+1)
            for vertex in (a,c,b,b,c,d):
                vertices.extend(vertex)
    return vertices

def ice_vertices():
    a, b = -.5, .5
    faces = (
        ((a,a,b),(b,a,b),(b,b,b),(a,b,b)),
        ((b,a,b),(b,a,a),(b,b,a),(b,b,b)),
        ((a,b,b),(b,b,b),(b,b,a),(a,b,a)),
        ((a,a,a),(a,a,b),(a,b,b),(a,b,a)),
        ((b,a,a),(a,a,a),(a,b,a),(b,b,a)),
        ((a,a,a),(b,a,a),(b,a,b),(a,a,b)),
    )
    uv = ((0,0), (1,0), (1,1), (0,1))
    vertices = array("f")
    for index, face in enumerate(faces):
        for corner in (0,1,2,0,2,3):
            vertices.extend((*face[corner], *uv[corner], index))
    return vertices


@dataclass
class Framebuffer:
    frame: object
    texture: object

    def close(self):
        self.frame.release()
        self.texture.release()


class SceneRenderer:
    def __init__(self, context):
        self.context = context
        self.scene = context.program(vertex_shader=SCENE, fragment_shader=POINTS)
        self.count_shader = context.program(vertex_shader=COUNT_PARTICLES, fragment_shader=POINTS)
        self.greeting_shader = context.program(vertex_shader=GREETING_PARTICLES, fragment_shader=POINTS)
        self.sky = context.program(vertex_shader=SKY, fragment_shader=POINTS)
        self.accents = context.program(vertex_shader=TREE_ACCENTS,fragment_shader=POINTS)
        self.fire = context.program(vertex_shader=FIREWORKS, fragment_shader=POINTS)
        self.marker = context.program(vertex_shader=MARKERS, fragment_shader=POINTS)
        self.star = context.program(vertex_shader=STARVERTEX, fragment_shader=STARFRAGMENT)
        self.ice = context.program(vertex_shader=ICEVERTEX, fragment_shader=ICEFRAGMENT)
        self.blur = context.program(vertex_shader=SCREEN, fragment_shader=BLOOMPASS)
        self.composite = context.program(vertex_shader=SCREEN, fragment_shader=COMPOSITE)

        self.buffers = []
        fields = particle_fields()
        rng = random.Random(321)
        heart = fields["heart"]
        start = array("f", (heart[i*5+j] for i in rng.sample(range(HEART_COUNT),DIGIT_COUNT)
                            for j in range(3)))
        samples = {digit:digit_particles(digit,DIGIT_COUNT) for digit in (3,2,1,0)}
        seeds = array("f",(rng.random() for _ in range(DIGIT_COUNT)))
        digit_buffers = {}
        for digit, coords in samples.items():
            data = array("f")
            for index, seed in enumerate(seeds):
                data.extend(coords[3*index:3*index+3])
                data.append(seed)
            if digit == 0:
                data *= math.ceil(sum(TREE_LAYERS)/DIGIT_COUNT)
            digit_buffers[digit] = context.buffer(data.tobytes())
        start_buffer = context.buffer(start.tobytes())
        self.buffers.extend([start_buffer,*digit_buffers.values()])
        # Reuse every digit as the source of the next, including zero as the tree origin.
        self.digit_data = {}
        for digit in (3,2,1,0):
            start_binding = ((start_buffer,"3f","aStart") if digit == 3
                             else (digit_buffers[digit+1],"3f 4x","aStart"))
            self.digit_data[digit] = context.vertex_array(self.count_shader,[
                start_binding,(digit_buffers[digit],"4f","aEnd"),
            ])
        font_path = next((path for path in CHINESE_FONTS if Path(path).is_file()),None)
        font = pg.font.Font(font_path,256)
        font.set_bold(True)
        letters, self.greeting_width = glyph_particles(
            GREETING_TEXT,font,GREETING_PARTICLE_COUNT,0,.004,.09)
        letter_data = array("f")
        for index in range(GREETING_PARTICLE_COUNT):
            letter_data.extend(letters[3*index:3*index+3])
            letter_data.append(seeds[index])
        letter_buffer = context.buffer(letter_data.tobytes())
        self.buffers.append(letter_buffer)
        self.greeting_data = {}
        for key,source,target in ((3,digit_buffers[3],digit_buffers[3]),
                                  (2,digit_buffers[3],digit_buffers[2]),
                                  (1,digit_buffers[2],digit_buffers[1]),
                                  (GREETING_TEXT,digit_buffers[1],letter_buffer)):
            self.greeting_data[key] = context.vertex_array(self.greeting_shader,[
                (source,"3f 4x","aStart"),(target,"4f","aEnd"),
            ])
        for name in ("tree","heart"):
            buffer = context.buffer(fields[name].tobytes())
            self.buffers.append(buffer)
            zero_binding = ((digit_buffers[0],"4f","aZero") if name == "tree"
                            else (buffer,"4f 4x","aZero"))
            geometry = context.vertex_array(self.scene,[
                (buffer,"4f 1f","aData","aLane"),zero_binding,
            ])
            setattr(self,name+"_data",geometry)
        self.sky_data = self.geometry(self.sky, fields["sky"], "4f", "aData")
        randomizer = random.Random(1205)
        self.ribbon_data = self.geometry(self.accents,
            array("f",(randomizer.random() for _ in range(60_000*4))),"4f","aData")
        self.ground_data = self.geometry(self.accents,
            array("f",(randomizer.random() for _ in range(178_000*4))),"4f","aData")
        fire_data = array("f")
        for index in range(FIREWORK_COUNT):
            fire_data.extend((randomizer.random(),randomizer.random(),
                              randomizer.random(),randomizer.random(),index))
        self.fire_data = self.geometry(self.fire,fire_data,"4f 1f","aData","aIndex")
        sparkle_rng = random.Random(1225)
        self.greeting_sparkles = tuple(
            (sparkle_rng.uniform(-.96,.96),(-1)**i*sparkle_rng.uniform(.29,.93),
             sparkle_rng.uniform(10,24),sparkle_rng.random(),
             GREETING_SPARKLE_COLORS[i%len(GREETING_SPARKLE_COLORS)])
            for i in range(44)
        )
        self.star_data = self.geometry(self.star, star_vertices(), "3f 3f", "aPosition", "aColor")
        self.ice_data = self.geometry(self.ice, ice_vertices(), "3f 2f 1f", "aPosition", "aUV", "aFace")
        self.decor_shader = context.program(vertex_shader=DECOR_VERTEX,fragment_shader=DECOR_FRAGMENT)
        self.decor_meshes = [self.geometry(self.decor_shader,holiday_mesh(style),"3f 3f 2f",
                                          "aPosition","aNormal","aUV") for style in range(3)]
        self.decor_items = tuple(holiday_decorations())
        self.marker_buffer = context.buffer(reserve=256*9*4,dynamic=True)
        self.marker_data = context.vertex_array(self.marker, [
            (self.marker_buffer, "4f 4f 1f", "aPosition", "aColor", "aShape")
        ])
        self.blur_data = context.vertex_array(self.blur, [])
        self.composite_data = context.vertex_array(self.composite, [])
        self.targets = []
        self.size = (0, 0)
        self.ornament_positions = [None] * len(ORNAMENTS)

    def geometry(self, program, data, pattern, *names):
        buffer = self.context.buffer(data.tobytes())
        self.buffers.append(buffer)
        return self.context.vertex_array(program, [(buffer, pattern, *names)])

    def allocate(self, dimensions):
        texture = self.context.texture(dimensions, 4)
        texture.filter = gl.LINEAR, gl.LINEAR
        texture.repeat_x = texture.repeat_y = False
        return Framebuffer(self.context.framebuffer(color_attachments=[texture]), texture)

    def resize(self, size):
        if size == self.size:
            return
        self.size = size
        self.aspect = size[0] / size[1]
        self.matrix = camera_matrix(self.aspect)
        self.vp = struct.pack("16f", *self.matrix)
        for target in self.targets:
            target.close()
        scale = min(1, math.sqrt(3_100_000 / math.prod(size)))
        width, height = (max(1, round(value * scale)) for value in size)
        self.dpr = scale * clamp(height / 900 / scale, .72, 1.42)
        half = ((width + 1) // 2, (height + 1) // 2)
        wide = ((width + 4) // 5, (height + 4) // 5)
        self.targets = [self.allocate(dimensions) for dimensions in ((width,height),half,half,wide,wide)]

    def backdrop(self,time,snow,fireworks=1,opacity=1,letters=(0,0)):
        self.sky["uTime"].value = time
        self.sky["uSnow"].value = snow
        self.sky["uDpr"].value = self.dpr
        self.sky["uAspect"].value = self.aspect
        self.sky["uOpacity"].value = opacity
        self.sky_data.render(gl.POINTS)
        if not fireworks:
            return
        phase = (time + .35) % 6.15
        x = .55 + .045 * math.sin(math.floor((time + .35) / 6.15) * 2.4)
        y = .46 if self.aspect < .85 else .48
        self.draw_fireworks(phase,(((x,y),1.25,1,1.73,(1,.46,.10)),
                                   ((x+.20,y+.17),3.30,.59,3.46,(1,.46,.10))),
                            fireworks,letters)

    def draw_fireworks(self, phase, bursts, opacity=1, letters=(0,0)):
        self.fire["uDpr"].value = self.dpr
        self.fire["uAspect"].value = self.aspect
        self.fire["uOpacity"].value = opacity
        self.fire["uLetters"].value = letters
        size_factor = min(1,self.aspect/.82) if letters[0] else 1
        for center, start, scale, seed, tint in bursts:
            if not start - .65 < phase < start + 3.05:
                continue
            self.fire["uTime"].value = phase - start
            self.fire["uCenter"].value = center
            self.fire["uScale"].value = scale*size_factor
            self.fire["uSeed"].value = seed
            self.fire["uTint"].value = tint
            self.fire_data.render(gl.POINTS)

    def greeting_backdrop(self,age,opacity,text_y):
        if opacity < .002:
            return
        self.draw_fireworks(age,GREETING_FIREWORKS,opacity,(.80,text_y))
        marks = array("f")
        for x,y,size,seed,color in self.greeting_sparkles:
            x += .026*math.sin(age*.8+seed*23)
            y += .022*math.cos(age*.5+seed*37)
            pulse = (.5+.5*math.sin(age*(1.7+seed)+seed*math.tau))**3
            outside_text = smooth(.14,.31,abs(y-text_y))
            light = opacity*outside_text*(.17+.83*pulse)
            marks.extend((x,y,0,size,*color,.91*light,2))
            marks.extend((x,y,0,size*.31,*color,.66*light,0))
        self.draw_markers(marks,SCREEN_MATRIX)

    def particles(self, geometry, time, age, spread, angle, beat, opacity, mode,
                  hand_yaw,pitch,zero_angle=None,write=1.115):
        if opacity < .002:
            return
        self.scene["uVP"].write(self.vp if mode == 1 else self.tree_vp)
        uniforms = {
            "uTime": time, "uAge": age, "uSpread": spread, "uRotation": angle,
            "uDpr": self.dpr, "uBeat": beat, "uOpacity": opacity, "uMode": mode,
            "uFromZero": int(zero_angle is not None), "uZeroAngle": zero_angle or 0.0,
            "uWrite": write, "uBuildTime": TREE_BUILD_TIME, "uPitch": pitch, "uHandYaw": hand_yaw,
        }
        for key, value in uniforms.items():
            self.scene[key].value = value
        geometry.render(gl.POINTS,vertices=geometry.vertices)

    @staticmethod
    def write_progress(age):
        return 1.115*smooth(.49,TREE_BUILD_TIME,age)

    def tier_opacity(self,y,age):
        height = clamp((y+2.23)/4.46,0,1)
        return smooth(.018,.115,self.write_progress(age)-height)

    def tree_accents(self,time,age,spread,angle,pitch,presence,forming,write):
        opacity = presence*(1-smooth(.055,.69,spread))
        if opacity < .002:
            return
        ground = opacity*smooth(.50,2.15,age)
        program = self.accents
        program["uVP"].write(self.tree_vp)
        program["uTime"].value = time
        program["uDpr"].value = self.dpr
        program["uRotation"].value = angle
        program["uPitch"].value = pitch
        program["uWrite"].value = write
        program["uOpacity"].value = ground
        program["uGround"].value = 1
        self.ground_data.render(gl.POINTS)
        core = ground*(.71+.23*math.sin(time*2.2))
        self.draw_markers(array("f",(
            0,-2.38,0,122,1,.44,.42,core*.24,0,
            0,-2.37,0,57,1,.74,.42,core*.41,0,
            0,-2.36,0,19,1,.91,.69,core*.55,1,
        )))
        program["uOpacity"].value = opacity*smooth(.49,.85,age)
        program["uGround"].value = 0
        self.ribbon_data.render(gl.POINTS)
        if forming and 0 < write < 1.095:
            h = min(write,1)
            theta = .85+35.8*h+angle
            r = 1.89*(1-h)**.88+.052
            x,y,z = pitch_position((r*math.cos(theta),-2.23+4.46*h,r*math.sin(theta)),pitch)
            strength = opacity*smooth(.002,.05,h)*(1-smooth(.998,1.095,write))
            self.draw_markers(array("f",(
                x,y,z,68,1,.86,.96,strength*.76,2,
                x,y,z,44,.94,.77,1,strength*.46,0,
                x,y,z,13,1,.98,1,strength*1.13,1,
            )))

    def draw_markers(self,marks,vp=None):
        if marks:
            self.marker_buffer.write(marks.tobytes())
            self.marker["uVP"].write(self.tree_vp if vp is None else vp)
            self.marker["uDpr"].value = self.dpr
            self.marker_data.render(gl.POINTS,vertices=len(marks)//9)

    def tree_decorations(self,time,age,spread,angle,pitch,presence,forming,front):
        visibility = presence * (1-smooth(.13,.76,spread))
        if not forming:
            visibility *= smooth(1.1,2.65,age)
        if visibility < .005:
            return

        def emerge(height):
            return visibility*(self.tier_opacity(height,age) if forming else 1)

        def anchor(h,azimuth,offset):
            radius = 1.89*(1-h)**.88 + offset
            return radius*math.cos(azimuth),-2.23+4.46*h,radius*math.sin(azimuth)

        self.context.blend_func = gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA
        program = self.decor_shader
        program["uVP"].write(self.tree_vp)
        fixtures = []
        for index,(h,phase,style,tint,size) in enumerate(self.decor_items):
            azimuth = phase+angle+.025*math.sin(time*1.7+index)
            point = anchor(h,azimuth,.055)
            x,y,z = pitch_position(point,pitch)
            if (z >= 0) == front:
                fixtures.append((z,index,x,y,point[1],style,tint,size))
        fixtures.sort()
        marks = array("f")
        for z,index,x,y,height,style,tint,size in fixtures:
            opacity = emerge(height)
            if opacity < .008:
                continue
            y += .025*math.sin(time*1.48+index*1.9)
            yaw = angle+index*.79+.16*math.sin(time*1.1+index)
            program["uModel"].write(struct.pack("16f",*rotation_model(x,y,z,size,yaw,pitch)))
            program["uOpacity"].value = opacity*(.74 if front else .30)
            program["uTint"].value = tint
            program["uStyle"].value = style
            self.context.enable(gl.CULL_FACE)
            self.context.cull_face = "front"
            self.decor_meshes[style].render(gl.TRIANGLES)
            self.context.disable(gl.CULL_FACE)
            marks.extend((x,y+size*.89,z+.025,4.4,1,.76,.37,.87*opacity,1))
            marks.extend((x,y,z+.075,23,tint[0],tint[1],tint[2],.29*opacity,0))
        for index in range(74):
            h = .035+.91*index/73
            point = anchor(h,h*35.5+angle+1.2,.045)
            x,y,z = pitch_position(point,pitch)
            if (z >= 0) != front:
                continue
            opacity = emerge(point[1])
            if opacity < .008:
                continue
            tint = DECOR_COLORS[index%len(DECOR_COLORS)]
            twinkle = .68+.32*math.sin(time*2.9+index*1.83)
            marks.extend((x,y,z,18,*tint,opacity*twinkle*.70,0))
            marks.extend((x,y,z+.02,6.7,*tint,opacity*(.57+.50*twinkle),1))
        self.context.blend_func = gl.ONE,gl.ONE
        self.draw_markers(marks)

    def tree_details(self,time,age,spread,angle,pitch,presence,interactive,forming):
        opacity = presence * (smooth(.95,2.0,age) if forming else smooth(1.05,2.65,age))
        visible = opacity * (1 - smooth(.10,.83,spread))
        star_visible = visible * (smooth(5.25,TREE_BUILD_TIME,age) if forming else 1)
        flare = .83 + .12 * math.sin(time*3.17) + .13 * math.sin(time*8.7)
        marks = array("f")

        def point(position, size, color, alpha, shape=0):
            marks.extend((*position, size, *color, alpha, shape))

        if opacity > .003:
            self.context.blend_func = gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA
            if star_visible > .001:
                self.star["uVP"].write(self.tree_vp)
                tip = pitch_position((0,2.43,0),pitch)
                self.star["uModel"].write(struct.pack("16f",*rotation_model(
                    *tip,1,angle+.30*math.sin(time*.78),pitch)))
                self.star["uOpacity"].value = star_visible * .95
                self.star_data.render(gl.TRIANGLES)
                star = pitch_position((0,2.46,.19),pitch)
                point(star, 130 + 16 * flare, (1,.88,.70), star_visible * .51)
                point(star, 57 + 24 * flare, (1,.97,.87), star_visible * .89, 2)
                point(pitch_position((0,2.87,.24),pitch), 37 + 41 * flare, (1,.98,.92), star_visible * 1.56, 2)
                point(star, 12 + 8 * flare, (1,1,1), star_visible * 1.02, 1)
                for index,(x,y,z) in enumerate(((-.42,2.74,.10),(.38,2.62,.16),(-.19,2.37,.32))):
                    sparkle = .37+.32*math.sin(time*4.1+index*1.93)
                    point(pitch_position((x,y,z),pitch),29+14*sparkle,(1,.94,.99),
                          star_visible*sparkle,2)
            self.ice["uVP"].write(self.tree_vp)
            self.ice["uTime"].value = time
            self.ice["uOpacity"].value = opacity * (1 - spread * .21)
            for index, (x,y,z,size,turn) in enumerate(CUBES):
                height = y + .075 * math.sin(time * .86 + index * 1.71)
                self.ice["uModel"].write(struct.pack("16f", *rotation_model(
                    x,height,z,size,turn+.055*math.sin(time+index))))
                self.ice["uExpression"].value = index
                for face in (4,5,1 if turn > 0 else 3,2,0):
                    self.ice_data.render(gl.TRIANGLES, vertices=6, first=face*6)
                point((x,height-.25,z+.27), 76 + size * 22, (.25,.67,1), opacity * .27)
                point((x,height+.22,z+.29), 14, (.54,.86,1), opacity * .38, 2)
            self.context.blend_func = gl.ONE, gl.ONE

        c, s = math.cos(angle), math.sin(angle)
        for index, ornament in enumerate(ORNAMENTS):
            x,y,z = ornament.position
            x += .029 * math.sin(time * 1.4 + index * 1.8)
            y += .03 * math.sin(time * 1.73 + index)
            z += .04
            pos = pitch_position((c*x-s*z,y,s*x+c*z),pitch)
            revealed = visible * (self.tier_opacity(y,age) if forming else 1)
            self.ornament_positions[index] = (
                project(self.tree_matrix, pos, self.size) if interactive and revealed > .36 and pos[2] > .05
                else None
            )
            if revealed < .005:
                continue
            strength = revealed * (.74 + .17 * math.sin(time * 2.5 + index))
            point((pos[0],pos[1]+.083,pos[2]), 4, ornament.color, strength * .79, 1)
            point(pos, 23, ornament.color, strength * .63)
            point(pos, 11, ornament.color, strength * 1.35, 1)
            point((pos[0]-.019,pos[1]+.018,pos[2]+.025), 4.7, (1,1,.98), strength, 1)
        self.draw_markers(marks)

    def blur_pass(self, source, destination, x, y, extract):
        destination.frame.use()
        source.texture.use(location=0)
        self.blur["uImage"].value = 0
        self.blur["uStep"].value = x / source.frame.width, y / source.frame.height
        self.blur["uExtract"].value = extract
        self.blur_data.render(gl.TRIANGLES, vertices=3)

    def countdown_particles(self,state):
        number = state.countdown
        if state.scene != "heart" or number is None:
            return
        program = self.count_shader
        program["uVP"].write(self.vp)
        program["uTime"].value = state.time
        program["uDpr"].value = self.dpr
        program["uMorph"].value = clamp((state.time-state.digit_started)/DIGIT_MORPH,0,1)
        program["uSpread"].value = state.spread["heart"]
        program["uFirst"].value = int(number == 3)
        program["uDigit"].value = number
        program["uPreviousAngle"].value = (state.count_origin_angle if number == 3
                                            else state.digit_angle(state.time))
        program["uAngle"].value = state.digit_angle(state.time)
        program["uStartBeat"].value = state.count_origin_beat
        program["uStartPitch"].value = state.count_origin_pitch
        self.digit_data[number].render(gl.POINTS,vertices=DIGIT_COUNT)

    def greeting_particles(self,state,return_progress):
        age = state.greeting_age
        number = state.countdown
        if age is None and (state.scene != "tree" or number is None):
            return
        width,height = self.size
        digit_height = min(height*.32,width*.23)
        digit_scale = digit_height/GLYPH_HEIGHT
        # The glyph data for numerals has a .11-unit vertical baseline offset.
        digit_layout = (.30*width,-.11*digit_scale,digit_scale)
        tints = {3:(1,.56,.31),2:(.99,.37,.52),1:(.65,.47,1)}
        program = self.greeting_shader
        program["uTime"].value = state.time
        program["uDpr"].value = self.dpr
        program["uPixelsToClip"].value = 2/width,2/height
        program["uGreetingWidth"].value = self.greeting_width if age is not None else 0
        if age is None:
            key = number
            morph = clamp((state.time-state.digit_started)/DIGIT_MORPH,0,1)
            program["uStartLayout"].value = (
                (digit_layout[0]+width*.035,digit_layout[1],digit_scale*1.4)
                if number == 3 else digit_layout
            )
            program["uEndLayout"].value = digit_layout
            program["uStartTint"].value = tints[min(number+1,3)]
            program["uEndTint"].value = tints[number]
            fade = smooth(0,.6,morph) if number == 3 else 1
            program["uOpacity"].value = fade*clamp(digit_height/180,.48,1.30)
        else:
            key = GREETING_TEXT
            morph = clamp(age/GREETING_MORPH,0,1)
            text_scale = min(height*.15/GLYPH_HEIGHT,width*.80/self.greeting_width)
            program["uStartLayout"].value = digit_layout
            program["uEndLayout"].value = (0,height*.29*return_progress,
                                           text_scale*(1-.12*return_progress))
            program["uStartTint"].value = tints[1]
            program["uOpacity"].value = clamp(text_scale*GLYPH_HEIGHT/110,.40,1.22)
        program["uMorph"].value = morph
        self.greeting_data[key].render(gl.POINTS,vertices=GREETING_PARTICLE_COUNT)

    def render(self, destination, size, state):
        self.resize(size)
        base, half_a, half_b, wide_a, wide_b = self.targets
        base.frame.use()
        base.frame.clear(0, 0, 0, 1)
        self.context.enable_only(gl.BLEND | gl.PROGRAM_POINT_SIZE)
        self.context.blend_func = gl.ONE, gl.ONE
        time = state.time
        age_tree = time - state.started["tree"]
        tree_countdown = state.scene == "tree" and state.countdown is not None
        greeting_age = state.greeting_age
        return_progress = 0.0
        if greeting_age is not None:
            return_progress = smooth(GREETING_MORPH+GREETING_HOLD,
                                     GREETING_MORPH+GREETING_HOLD+GREETING_RETURN,greeting_age)
            tree_layout = (.72,0,-.70+.52*return_progress)
        elif tree_countdown:
            shift = smooth(0,DIGIT_MORPH,time-state.countdown_started)
            tree_layout = (1-.24*shift,-.20*shift,0)
        else:
            tree_layout = None
        self.tree_matrix = place_camera(self.matrix,*tree_layout) if tree_layout else self.matrix
        self.tree_vp = struct.pack("16f",*self.tree_matrix) if tree_layout else self.vp
        tree_presence = 0 if state.greeting_alone else state.presence["tree"]
        snow = tree_presence*smooth(.13,1.5,age_tree)
        celebration = 0.0
        if greeting_age is None:
            self.backdrop(time,snow,fireworks=not tree_countdown)
        else:
            celebration = smooth(0,.42,greeting_age)*(1-return_progress)
            text_y = .58*return_progress
            self.backdrop(time,max(snow,.63*celebration),fireworks=.70*return_progress,
                          opacity=.4+.6*max(celebration,return_progress),letters=(.80,text_y))
            self.greeting_backdrop(greeting_age,celebration,text_y)
        age_heart = time - state.started["heart"]
        origin = state.tree_origin_angle if state.scene == "tree" else None
        forming = origin is not None and age_tree < TREE_BUILD_TIME
        turn = math.tau * smooth(.23,TREE_BUILD_TIME,age_tree) if origin is not None else 0.0
        sway = smooth(TREE_BUILD_TIME,TREE_BUILD_TIME+.8,age_tree) if origin is not None else 1.0
        tree_angle = turn + math.sin(time*.22)*.17*sway + state.orbit
        heart_angle = state.heart_angle
        beat = heartbeat(time)
        tree_spread, heart_spread = state.spread["tree"], state.spread["heart"]
        pitch = state.pitch
        write = self.write_progress(age_tree) if forming else 1.115
        self.tree_accents(time,age_tree,tree_spread,tree_angle,pitch,tree_presence,forming,write)
        self.tree_decorations(time,age_tree,tree_spread,tree_angle,pitch,tree_presence,forming,False)
        self.particles(self.tree_data,time,age_tree,tree_spread,tree_angle,0,tree_presence,0,
                       state.orbit,pitch,origin,write)
        self.particles(self.heart_data,time,age_heart,heart_spread,heart_angle,
                       beat*(1-heart_spread),state.presence["heart"],1,state.orbit,pitch)
        self.countdown_particles(state)
        self.tree_details(time,age_tree,tree_spread,tree_angle,pitch,tree_presence,
                          state.scene == "tree" and not tree_countdown,forming)
        self.tree_decorations(time,age_tree,tree_spread,tree_angle,pitch,tree_presence,forming,True)
        self.greeting_particles(state,return_progress)

        self.context.disable(gl.BLEND)
        self.blur_pass(base, half_a, 1, 0, 1)
        self.blur_pass(half_a, half_b, 0, 1, 0)
        self.blur_pass(half_b, wide_a, 2, 0, 0)
        self.blur_pass(wide_a, wide_b, 0, 2, 0)
        destination.use()
        self.context.viewport = (0, 0, *size)
        for slot, (name, target) in enumerate((("uImage",base),("uBloom",half_b),("uHaze",wide_b))):
            target.texture.use(location=slot)
            self.composite[name].value = slot
        x,y = project(self.tree_matrix,pitch_position((0,2.46,.19),pitch),size)
        self.composite["uStar"].value = x / size[0], 1 - y / size[1]
        self.composite["uAspect"].value = self.aspect
        self.composite["uCelebration"].value = celebration
        self.composite["uCounting"].value = (float(state.countdown is not None)
            if greeting_age is None else .44*(1-return_progress))
        star_light = smooth(5.3,TREE_BUILD_TIME,age_tree) if forming else smooth(1.2,2.8,age_tree)
        self.composite["uStarPower"].value = (tree_presence * star_light
            * (1-smooth(.10,.83,tree_spread)) * (.86+.14*math.sin(time*3.17)))
        self.composite_data.render(gl.TRIANGLES, vertices=3)



# 按钮、文字和照片

VERTEX = """#version 330 core
in vec2 aPosition;
in vec2 aUV;
out vec2 vUV;
void main() {
    gl_Position = vec4(aPosition, 0.0, 1.0);
    vUV = aUV;
}
"""
FRAGMENT = """#version 330 core
in vec2 vUV;
uniform sampler2D uTexture;
uniform float uOpacity;
out vec4 color;
void main() {
    color = texture(uTexture, vUV);
    color.a *= uOpacity;
}
"""

FROST = (201, 222, 236)
MUTED = (135, 157, 174)
GOLD = (255, 238, 199)
LINKS = ((0,1,2,3,4),(0,5,6,7,8),(5,9,10,11,12),
         (9,13,14,15,16),(13,17,18,19,20),(0,17))
CHINESE_FONTS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
)
SCRIPT_FONTS = (
    "/System/Library/Fonts/Supplemental/SnellRoundhand.ttc",
    "/System/Library/Fonts/Supplemental/Apple Chancery.ttf",
)


class Overlay:
    def __init__(self, context):
        self.context = context
        self.program = context.program(vertex_shader=VERTEX, fragment_shader=FRAGMENT)
        self.buffer = context.buffer(reserve=4 * 4 * 4, dynamic=True)
        self.mesh = context.vertex_array(self.program, [(self.buffer, "2f 2f", "aPosition", "aUV")])
        self.fonts = {}
        self.cached = {}
        self.hits = {}
        self.cards = {}
        self.camera_texture = None
        self.camera_pixels = None
        self.camera_surface = None
        self.camera_size = None
        self.size = (0, 0)
        self.chinese = next((path for path in CHINESE_FONTS if Path(path).is_file()), None)
        self.script = next((path for path in SCRIPT_FONTS if Path(path).is_file()), None)

    def cache(self, key, factory):
        if key not in self.cached:
            if len(self.cached) >= 96:
                oldest = next(iter(self.cached))
                self.cached.pop(oldest).release()
            self.cached[key] = self.texture(factory())
        return self.cached[key]

    def texture(self, surface):
        return self.context.texture(surface.get_size(), 4, pg.image.tobytes(surface, "RGBA"))

    def font(self, size, kind="ui"):
        key = (int(size), kind)
        if key not in self.fonts:
            path = self.script if kind == "script" else self.chinese
            self.fonts[key] = pg.font.Font(path, key[0])
            if kind == "headline":
                self.fonts[key].set_bold(True)
            if kind == "script" and not self.script:
                self.fonts[key].set_italic(True)
        return self.fonts[key]

    def label(self, text, size, color=FROST, kind="ui"):
        return self.cache(("text", text, int(size), color, kind),
                          lambda: self.font(size, kind).render(text, True, color))

    def quad(self, texture, rect, alpha=1, yaw=0, roll=0):
        x, y, w, h = rect
        c, s = math.cos(roll), math.sin(roll)
        cos_y, sin_y = math.cos(yaw), math.sin(yaw)
        vertices = array("f")
        for u, v in ((0,0),(0,1),(1,0),(1,1)):
            local_x, local_y = (u-.5)*w, (v-.5)*h
            local_x, z = local_x*cos_y, local_x*sin_y
            depth = 1 / (1 + z / max(220, w*2.4))
            px = x+w*.5 + (local_x*c-local_y*s)*depth
            py = y+h*.5 + (local_x*s+local_y*c)*depth
            vertices.extend((2*px/self.size[0]-1, 1-2*py/self.size[1], u, v))
        self.buffer.write(vertices.tobytes())
        texture.use(location=0)
        self.program["uTexture"].value = 0
        self.program["uOpacity"].value = alpha
        self.mesh.render(gl.TRIANGLE_STRIP, vertices=4)

    def text(self, caption, x, y, size=13, color=FROST, kind="ui"):
        texture = self.label(caption, size, color, kind)
        self.quad(texture, (x,y,*texture.size))

    def panel_image(self, w, h, active=False, hover=False):
        surface = pg.Surface((w,h), pg.SRCALPHA)
        outline = (115, 170, 207, 151) if active or hover else (111, 147, 176, 80)
        color = (15, 31, 42, 243) if active or hover else (7, 13, 19, 236)
        pg.draw.rect(surface, color, surface.get_rect(), border_radius=9)
        pg.draw.rect(surface, outline, surface.get_rect(), width=1, border_radius=9)
        return surface

    def button(self, action, caption, rect, mouse, active=False, icon=None, shortcut=None):
        rect = pg.Rect(rect)
        self.hits[action] = rect
        hover = rect.collidepoint(mouse)
        key = ("panel", rect.size, active, hover)
        self.quad(self.cache(key, lambda: self.panel_image(*rect.size, active, hover)), rect)
        if not caption:
            self.quad(self.icon(icon), (rect.centerx-8,rect.centery-8,16,16))
            return
        label = self.label(caption, 13, (240,250,255) if active else FROST)
        if icon:
            self.quad(self.icon(icon), (rect.x+11, rect.centery-8, 16,16))
        start = rect.x+36 if icon else rect.centerx-label.width//2
        if shortcut:
            self.text(shortcut, rect.right-19, rect.centery-7, 11, MUTED)
        self.quad(label, (start,rect.centery-label.height//2,*label.size))

    def icon(self, name):
        def draw():
            art = pg.Surface((32,32), pg.SRCALPHA)
            color = (175, 224, 250, 255)
            if name == "tree":
                pg.draw.polygon(art, color, [(16,2),(23,12),(20,12),(27,21),(22,21),(30,28),
                                               (18,28),(18,31),(14,31),(14,28),(2,28),(10,21),
                                               (5,21),(12,12),(9,12)])
            elif name == "heart":
                points = []
                for step in range(33):
                    angle = step * math.tau / 32
                    x = math.sin(angle)**3
                    y = (13*math.cos(angle)-5*math.cos(2*angle)-2*math.cos(3*angle)-math.cos(4*angle))/16
                    points.append((16+12*x,14-12*y))
                pg.draw.lines(art,color,True,points,3)
            elif name == "full":
                for x, y, dx, dy in ((5,5,1,1),(27,5,-1,1),(5,27,1,-1),(27,27,-1,-1)):
                    pg.draw.lines(art,color,False,[(x+8*dx,y),(x,y),(x,y+8*dy)],3)
            elif name == "star":
                for start,end in (((16,3),(16,29)),((3,16),(29,16)),((7,7),(25,25)),((7,25),(25,7))):
                    pg.draw.line(art,color,start,end,2)
                pg.draw.circle(art,(235,249,255), (16,16), 4)
            return art
        return self.cache(("icon",name),draw)

    def aim(self, x, y, pinch=False, ornament=False):
        def draw():
            canvas = pg.Surface((34,34),pg.SRCALPHA)
            hue = (255,224,139) if pinch or ornament else (150,217,255)
            for radius,alpha in ((16,20),(14,32),(11,54)):
                pg.draw.circle(canvas,(*hue,alpha),(17,17),radius,width=1)
            pg.draw.circle(canvas,(*hue,239),(17,17),8 if not ornament else 13,width=2)
            if pinch:
                pg.draw.circle(canvas,(*hue,230),(17,17),4)
            return canvas
        self.quad(self.cache(("aim",pinch,ornament),draw),(x-17,y-17,34,34))

    def render(self, size, state, mouse, camera, hands, positions, notice, photo_images):
        self.size = size
        self.hits.clear()
        if state.greeting_alone:
            return
        w, h = size
        side = int(clamp(w*.034, 20, 60))
        top = int(clamp(h*.041, 15, 43))
        self.context.enable(gl.BLEND)
        self.context.blend_func = gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA

        for hand in hands:
            self.aim(*hand.position, pinch=hand.state=="pinch")
        highlight = [state.nearest(mouse, positions, 23)]
        highlight += [state.nearest(hand.position, positions, 37) for hand in hands]
        for index in set(highlight) - {-1}:
            self.aim(*positions[index], ornament=True)

        heading = "Merry Christmas"
        if (state.scene == "tree" and w >= 920 and state.countdown is None
                and state.greeting_started is None):
            title_size = int(clamp(w*.043,34,62))
            color = (255,242,251)
            title = self.label(heading,title_size,color,"script")
            while title.width > w*.30:
                title_size -= 2
                title = self.label(heading,title_size,color,"script")
            self.quad(title,(side+int(w*.055),int(h*.31),*title.size))
        elif state.countdown is None and state.greeting_started is None:
            color = (255,242,251) if state.scene == "tree" else GOLD
            title_size = int(clamp(min(w*.065,h*.11),35,104))
            title = self.label(heading,title_size,color,"script")
            while title.width > w*.90 and title_size > 28:
                title_size -= 3
                title = self.label(heading,title_size,color,"script")
            title_y = h-max(67,int(h*.084))-title.height
            self.quad(title,((w-title.width)//2,title_y,*title.size))

        if state.photo >= 0:
            self.photo(state, photo_images[state.photo])

        badge = (side,top,35,35)
        self.quad(self.cache(("badge",),lambda:self.panel_image(35,35)),badge)
        self.quad(self.icon("star"),(side+9,top+9,17,17))
        self.text("冬日粒子",side+47,top+7,17,(225,240,250),"headline")
        camera_name = {"starting":"正在开启…","on":"关闭摄像头"}.get(camera.status,"开启摄像头")
        self.button("camera",camera_name,(w-side-114,top,114,35),mouse,camera.status=="on")
        footer = h - int(clamp(h*.04, 15, 40)) - 32
        right = w - side
        self.button("full","",(right-38,footer,38,32),mouse,icon="full")
        right -= 47
        if state.scene == "tree":
            self.button("upload","更换照片",(right-84,footer,84,32),mouse)
            right -= 94
        if state.can_scatter:
            caption = "汇聚粒子" if state.scattered[state.scene] else "散开粒子"
            self.button("scatter",caption,(right-86,footer,86,32),mouse)
            right -= 96
        self.button("restart","从头开始",(right-90,footer,90,32),mouse)
        help_text = state.gesture_hint
        if help_text and w > 720:
            self.text(help_text,side,footer+8,12,MUTED)
        elif help_text and (state.scene == "heart" or state.tree_counting):
            label = self.label(help_text,11,MUTED)
            self.quad(label,((w-label.width)//2,footer-27,*label.size))
        if camera.status == "on":
            self.camera_preview(camera, hands, side, top+48)
        if notice:
            label = self.label(notice, 14, (223,242,253))
            nw, nh = min(w-24,label.width+28), 36
            nx, ny = (w-nw)//2,top+2
            self.quad(self.cache(("notice",nw),lambda:self.panel_image(nw,nh,True)), (nx,ny,nw,nh))
            self.quad(label,(nx+14,ny+(nh-label.height)//2,min(label.width,nw-24),label.height))

    def camera_preview(self, camera, hands, side, top):
        w = int(clamp(self.size[0]*.123,110,171))
        h = int(w*.75)
        x = self.size[0] - side - w
        shape = (w, h)
        if self.camera_size != shape:
            self.camera_surface = pg.Surface(shape, pg.SRCALPHA)
            if self.camera_texture:
                self.camera_texture.release()
            self.camera_texture = self.context.texture(shape,4)
            self.camera_size = shape
            self.camera_pixels = None
        packet = camera.packet
        signature = (id(packet), tuple(h.state for h in hands))
        if signature != self.camera_pixels:
            art = self.camera_surface
            art.fill((12,24,36,255))
            if packet:
                data, dims, _ = packet
                frame = pg.image.frombytes(data,dims,"RGB")
                frame = pg.transform.smoothscale(pg.transform.flip(frame,True,False),shape)
                art.blit(frame,(0,0))
                for hand_id, hand in enumerate(hands):
                    points = [((1-x)*w, y*h) for x,y in hand.points]
                    color = (255,225,152) if hand.state == "pinch" else ((159,248,211) if hand_id else (140,216,255))
                    for path in LINKS:
                        pg.draw.lines(art,color,False,[points[i] for i in path],1)
                    for point in points:
                        pg.draw.circle(art,color,point,2)
            pg.draw.rect(art,(126,179,213),art.get_rect(),width=1,border_radius=8)
            self.camera_texture.write(pg.image.tobytes(art,"RGBA"))
            self.camera_pixels = signature
        self.quad(self.camera_texture,(x,top,w,h))
        gestures = {"fist":"握拳","open":"摊掌","pinch":"捏合",
                    "count3":"3","count2":"2","count1":"1"}
        labels = [gestures[hand.state] for hand in hands if hand.state in gestures]
        caption = f"{len(hands)} 只手" if hands else "等待手掌"
        if labels:
            caption += " · " + "/".join(labels)
        text = self.label(caption,11)
        width = min(w-4,text.width+14)
        self.quad(self.cache(("camera-cap",width),lambda:self.panel_image(width,21)),(x+4,top+h-25,width,21))
        self.quad(text,(x+9,top+h-22,min(text.width,width-8),text.height))

    def photo(self, state, image):
        index = state.photo
        if self.cards.get(index, (None,None))[0] is not image:
            old = self.cards.get(index)
            if old:
                old[1].release()
            self.cards[index] = image, self.photo_texture(index,image)
        elif index not in self.cards:
            self.cards[index] = image, self.photo_texture(index,image)
        texture = self.cards[index][1]
        w,h = self.size
        width = clamp(w*.21,165,280)
        height = width*texture.height/texture.width
        cx, cy = w*.73, h*.45
        if state.owner is not None and state.photo_point:
            x,y = state.photo_point
            cx = x + (width/2+29) * (1 if x < w*.65 else -1)
            cy = y - 12
        cx = clamp(cx,width/2+12,w-width/2-12)
        cy = clamp(cy,height/2+60,h-height/2-70)
        inset = smooth(0,.28,state.time-state.photo_started)
        phase = (state.time-state.photo_started)*math.tau / 6.4
        yaw = .38*math.sin(phase) if state.owner is None else -.28*(1-inset)
        roll = .065*math.sin(phase-.6) if state.owner is None else 0
        cy -= 9 * math.sin(phase) if state.owner is None else 0
        rect = (cx-width/2,cy-height/2,width,height)
        self.quad(texture,rect,inset,yaw,roll)
        self.hits["close_photo"] = pg.Rect(rect[0]+width-33,rect[1]+height-29,32,28)

    def photo_texture(self,index,image):
        caption = ORNAMENTS[index].name
        if image is None:
            picture = painted_winter(index)
        else:
            name,picture = image
            caption = name
        surface = pg.Surface((376,315),pg.SRCALPHA)
        pg.draw.rect(surface,(17,27,39,252),surface.get_rect(),border_radius=14)
        pg.draw.rect(surface,(216,190,132,234),surface.get_rect(),width=2,border_radius=14)
        bounds = pg.Rect(10,10,356,267)
        zoom = max(bounds.w/picture.get_width(),bounds.h/picture.get_height())
        scaled = pg.transform.smoothscale(picture, (round(picture.get_width()*zoom),round(picture.get_height()*zoom)))
        area = pg.Rect((scaled.get_width()-bounds.w)//2,(scaled.get_height()-bounds.h)//2,*bounds.size)
        surface.blit(scaled,bounds,area)
        label = self.font(16).render(caption,True,GOLD)
        surface.blit(label,(13,284),pg.Rect(0,0,309,25))
        close = self.font(22).render("×",True,GOLD)
        surface.blit(close,(345,279))
        return self.texture(surface)


def painted_winter(index):
    """Paint a winter illustration for an ornament without a personal photo."""
    w,h = 516,387
    surface = pg.Surface((w,h))
    palettes = (((7,18,34),(58,120,139),(189,231,225)),
                ((8,19,43),(56,92,151),(197,216,245)),
                ((4,12,34),(36,76,101),(110,233,190)),
                ((23,15,32),(119,73,86),(255,177,126)),
                ((12,16,38),(56,82,104),(249,200,145)),
                ((7,14,25),(49,106,138),(197,232,251)))
    night, middle, bright = palettes[index]
    rng = random.Random(8200+index)

    def mix(a,b,t):
        return tuple(round(x+(y-x)*t) for x,y in zip(a,b))

    for y in range(h):
        pg.draw.line(surface,mix(night,middle,min(1,y/h*1.3)),(0,y),(w,y))
    for _ in range(180):
        x,y = rng.randrange(w),rng.randrange(h-95)
        pg.draw.circle(surface,mix(middle,(238,248,255),rng.uniform(.15,.75)),(x,y),rng.choice([1,1,1,2]))
    mx,my = 110+55*index,101
    for radius in range(53,14,-1):
        amount = .3*(1-(radius-14)/40)**2
        pg.draw.circle(surface,mix(mix(night,middle,.34),bright,amount),(mx,my),radius)
    pg.draw.circle(surface,bright,(mx,my),18 if index==1 else 13)
    if index == 2:
        for band in range(14):
            points=[(x,98+band*3+32*math.sin(x*.014+band*.065)) for x in range(-4,w+4,5)]
            pg.draw.lines(surface,mix(middle,bright,.16+.36*math.sin((band+1)/15*math.pi)),False,points,3)
    for layer in range(3):
        level=227+layer*41
        ridge=[(-30,h),(-30,level)]
        for j in range(12):
            ridge.extend(((j*49-16,level-rng.randint(12,85-14*layer)),(j*49+8,level+rng.randint(0,22))))
        pg.draw.polygon(surface,(mix(middle,bright,.51),middle,night)[layer],ridge+[(w+20,h)])
    ground=[(x,319+13*math.sin(x/w*math.tau+.8)) for x in range(-10,w+21,10)]
    pg.draw.polygon(surface,mix(middle,(211,227,244),.71),ground+[(w,h),(0,h)])
    forest=sorted(((rng.randrange(w),rng.randrange(324,h+5)) for _ in range(21)),key=lambda p:p[1])
    for x,y in forest:
        height=rng.randint(17,47)+(y-320)
        color=mix(night,middle,rng.random()*.32)
        for row in range(5):
            peak=y-height+height*row/7
            radius=height*(.091+row*.030)
            pg.draw.polygon(surface,color,[(x,peak),(x-radius,peak+height*.39),(x+radius,peak+height*.39)])
    if index in (3,4):
        pg.draw.rect(surface,night,(244,282,47,33))
        pg.draw.polygon(surface,night,[(236,283),(269,258),(299,283)])
        for x in (251,276):
            pg.draw.rect(surface,(255,218,147),(x,291,7,9))
    return surface



# 摄像头进程

WIDTH, HEIGHT = 480, 360
CAMERA_ERRORS = {
    11: "摄像头权限未开启。请在 macOS 系统设置中允许访问。",
    12: "未找到指定摄像头。",
    13: "摄像头启动失败。请检查摄像头是否被其他应用占用。",
}


def open_landmarker(mode):
    try:
        import mediapipe as mediapipe
        from mediapipe.tasks.python import vision
    except ImportError as error:
        raise RuntimeError("请先安装摄像头依赖。") from error

    options = vision.HandLandmarkerOptions(
        base_options=mediapipe.tasks.BaseOptions(model_asset_path=str(MODEL)),
        running_mode=mode(vision.RunningMode),
        num_hands=2,
        min_hand_detection_confidence=.54,
        min_hand_presence_confidence=.49,
        min_tracking_confidence=.52,
    )
    return mediapipe, vision.HandLandmarker.create_from_options(options)


def locate(detector, mediapipe, pixels, timestamp=None):
    image = mediapipe.Image(image_format=mediapipe.ImageFormat.SRGB, data=pixels)
    if timestamp is None:
        result = detector.detect(image)
    else:
        result = detector.detect_for_video(image, timestamp)
    return [[(point.x, point.y) for point in hand] for hand in result.hand_landmarks]


def send_latest(frames, packet):
    try:
        frames.put_nowait(packet)
    except queue.Full:
        pass


def capture(camera_index, stop, frames, reports):
    os.environ.setdefault("GLOG_minloglevel", "2")
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    camera_host = None
    try:
        import numpy as np
        prepare_camera_files()
        media, detector = open_landmarker(lambda mode: mode.VIDEO)
        with detector:
            camera_host = subprocess.Popen([str(CAMERA_HOST),str(camera_index)],
                                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE)
            last_timestamp = 0
            recording = False
            while not stop.is_set():
                frame = camera_host.stdout.read(WIDTH*HEIGHT*3)
                if len(frame) != WIDTH*HEIGHT*3:
                    if not stop.is_set():
                        code = camera_host.wait(timeout=1)
                        reports.put(("error",CAMERA_ERRORS.get(code,"摄像头已停止提供画面。")))
                    return
                if not recording:
                    reports.put(("on",""))
                    recording = True
                pixels = np.frombuffer(frame,dtype=np.uint8).reshape(HEIGHT,WIDTH,3)
                timestamp = max(last_timestamp + 1, time.monotonic_ns()//1_000_000)
                last_timestamp = timestamp
                landmarks = locate(detector,media,pixels,timestamp)
                preview = pixels[::2,::2]
                send_latest(frames,(preview.tobytes(),(WIDTH//2,HEIGHT//2),landmarks))
    except ImportError:
        reports.put(("error","缺少摄像头依赖。请安装依赖后重试。"))
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"摄像头：{error}", flush=True)
        reports.put(("error",str(error) if isinstance(error, RuntimeError) else "手势识别未启动，请检查摄像头权限。"))
    finally:
        if camera_host is not None:
            camera_host.stdout.close()
            if camera_host.poll() is None:
                camera_host.terminate()
            try:
                camera_host.wait(timeout=.4)
            except subprocess.TimeoutExpired:
                camera_host.kill()
                camera_host.wait()



class Camera:
    def __init__(self, index):
        self.index = index
        self.context = multiprocessing.get_context("spawn")
        self.status = "off"
        self.worker = None
        self.packet = None
        self.updated_at = 0
        self.frames = None
        self.reports = None
        self.stop_signal = None

    def start(self):
        self.close()
        self.frames = self.context.Queue(maxsize=1)
        self.reports = self.context.Queue()
        self.stop_signal = self.context.Event()
        self.worker = self.context.Process(target=capture, daemon=True,
                                           args=(self.index,self.stop_signal,self.frames,self.reports))
        self.worker.start()
        self.status = "starting"
        self.updated_at = time.monotonic()

    def poll(self):
        if self.worker is None:
            return None, None
        report = None
        try:
            while True:
                kind, content = self.reports.get_nowait()
                if kind == "on":
                    self.status = "on"
                else:
                    report = content
        except queue.Empty:
            pass
        if report or not self.worker.is_alive():
            self.close()
            return None, report or "摄像头服务已退出，请检查 macOS 摄像头权限。"
        try:
            packet = self.frames.get_nowait()
        except queue.Empty:
            if time.monotonic()-self.updated_at > (195 if self.status == "starting" else 6):
                self.close()
                return None, "摄像头未提供画面，请确认权限或重新开启。"
            return None, None
        self.packet = packet
        self.updated_at = time.monotonic()
        return packet[2], None

    def close(self):
        self.packet = None
        self.status = "off"
        if self.worker is None:
            return
        self.stop_signal.set()
        self.worker.join(timeout=.15)
        if self.worker.is_alive():
            self.worker.terminate()
            self.worker.join(timeout=.4)
        if self.worker.is_alive():
            self.worker.kill()
            self.worker.join(timeout=.2)
        self.worker.close()
        for channel in (self.frames,self.reports):
            channel.close()
            channel.cancel_join_thread()
        self.worker = None
        self.frames = self.reports = self.stop_signal = None



# 桌面窗口和程序入口

@dataclass
class HandCursor:
    position: tuple
    target: tuple
    state: str = "idle"
    points: tuple = ()
    pose: str = "idle"
    picked: bool = False


@dataclass
class Show:
    scene: str = "heart"
    time: float = 0
    orbit: float = 0
    orbit_target: float = 0
    pitch: float = 0
    pitch_target: float = 0
    palm_id: int | None = None
    palm_anchor: tuple[float,float] | None = None
    started: dict = field(default_factory=lambda: {"tree":0,"heart":-3.2})
    presence: dict = field(default_factory=lambda: {"tree":0,"heart":1})
    spread: dict = field(default_factory=lambda: {"tree":0,"heart":0})
    scattered: dict = field(default_factory=lambda: {"tree":False,"heart":False})
    photo: int = -1
    owner: int | None = None
    photo_point: tuple | None = None
    photo_started: float = 0
    hands: dict = field(default_factory=dict)
    tracker: HandTracker = field(default_factory=HandTracker)
    countdown: int | None = None
    queued_digits: list[int] = field(default_factory=list)
    fist_hand: int | None = None
    open_requested: bool = False
    countdown_started: float = 0
    digit_started: float = 0
    count_origin_angle: float = 0
    count_origin_beat: float = 0
    count_origin_pitch: float = 0
    tree_origin_angle: float | None = None
    greeting_started: float | None = None

    @property
    def heart_angle(self):
        return (HEART_ROTATION_SPEED*self.time+self.orbit) % math.tau

    def digit_angle(self, at):
        return .13*math.sin((at-self.countdown_started)*1.55)

    @property
    def tree_counting(self):
        return (self.scene == "tree" and self.greeting_started is None
                and self.time-self.started["tree"] >= TREE_BUILD_TIME)

    @property
    def greeting_age(self):
        return None if self.greeting_started is None else self.time-self.greeting_started

    @property
    def greeting_alone(self):
        age = self.greeting_age
        return age is not None and age < GREETING_MORPH+GREETING_HOLD

    @property
    def can_scatter(self):
        if self.scene == "tree":
            return self.countdown is None and not self.greeting_alone
        return self.countdown != 0 and 0 not in self.queued_digits

    @property
    def gesture_hint(self):
        next_step = self.queued_digits[-1] if self.queued_digits else self.countdown
        if self.scene == "tree":
            if self.tree_counting:
                return {
                    None:"再比出 3，开始圣诞倒数",
                    3:"比出 2，继续倒数",
                    2:"比出 1，完成倒数",
                    1:"",
                }[next_step]
            return "捏合取照片 · 摊掌散开，移动旋转 · 握拳汇聚"
        return {
            None:"对摄像头比出 3，开始粒子倒数",
            3:"比出 2，继续倒数",
            2:"比出 1，继续倒数",
            1:"握拳显示 0",
            0:("重新握拳，再摊开手掌" if self.fist_hand is None
               else "保持 0 · 摊开握拳的手，让粒子爆开"),
        }[next_step]

    def handle_count_gesture(self, event, hand_id):
        """Handle the next deliberate gesture. Return whether it belongs to the countdown."""
        if self.scene != "heart" and not self.tree_counting:
            return False
        step = self.queued_digits[-1] if self.queued_digits else self.countdown
        if step is None:
            if event != "count3":
                return False
            if self.scene == "heart":
                self.count_origin_angle = self.heart_angle
                self.count_origin_beat = heartbeat(self.time)*(1-self.spread["heart"])
                self.count_origin_pitch = self.pitch
            else:
                self.scatter(False)
            self.countdown_started = self.digit_started = self.time
            self.countdown = 3
        elif step == 3 and event == "count2":
            self.queued_digits.append(2)
        elif step == 2 and event == "count1":
            self.queued_digits.append(1)
        elif self.scene == "tree":
            return False
        elif step == 1 and event == "fist":
            self.queued_digits.append(0)
            self.fist_hand = hand_id
            self.scatter(False)
        elif step == 0 and event in ("fist","open"):
            if event == "fist":
                if self.fist_hand is None:
                    self.fist_hand = hand_id
            elif self.fist_hand == hand_id:
                self.open_requested = True
        else:
            return False
        return True

    def advance_countdown(self):
        if self.countdown is None or self.time-self.digit_started < MIN_DIGIT_DURATION:
            return
        if self.queued_digits:
            self.countdown = self.queued_digits.pop(0)
            self.digit_started = self.time
            return
        if self.scene == "tree":
            if self.countdown == 1:
                self.greeting_started = self.time
                self.countdown = None
            return
        if self.countdown != 0 or not self.open_requested:
            return
        self.tree_origin_angle = self.digit_angle(self.time)
        self.countdown = None
        self.open_requested = False
        self.fist_hand = None
        self.scene = "tree"
        self.spread["heart"] = 0
        self.started["tree"] = self.time
        self.presence["tree"] = 1
        self.orbit_target = self.orbit = 0
        self.pitch_target = self.pitch = 0

    def advance(self, dt):
        self.time += dt
        self.advance_countdown()
        for scene in self.presence:
            active = scene == self.scene and (not self.greeting_alone if scene == "tree"
                                              else self.countdown is None)
            self.presence[scene] += (active-self.presence[scene])*(1-math.exp(-dt*5.7))
            target = self.scattered[scene]
            self.spread[scene] += (target-self.spread[scene])*(1-math.exp(-dt*(5.9 if target else 5.0)))
        rotation_smoothing = 1-math.exp(-dt*11)
        self.orbit += (self.orbit_target-self.orbit)*rotation_smoothing
        self.pitch += (self.pitch_target-self.pitch)*rotation_smoothing
        smoothing = 1-math.exp(-dt*29)
        for identity, hand in self.hands.items():
            hand.position = tuple(old+(new-old)*smoothing for old,new in zip(hand.position,hand.target))
            if identity == self.owner:
                self.photo_point = hand.position

    def nearest(self, point, positions, radius):
        if (self.scene != "tree" or self.scattered["tree"]
                or self.countdown is not None or self.greeting_alone):
            return -1
        best = -1
        for index, location in enumerate(positions):
            if location is not None:
                distance = math.dist(location,point)
                if distance < radius:
                    radius, best = distance, index
        return best

    def show_photo(self, index, owner=None):
        self.photo = index
        self.owner = owner
        self.photo_point = self.hands[owner].position if owner is not None else None
        self.photo_started = self.time

    def close_photo(self):
        self.photo = -1
        self.owner = None
        self.photo_point = None

    def scatter(self, spread):
        self.scattered[self.scene] = spread
        if spread:
            self.release_photo()
        else:
            self.close_photo()

    def release_photo(self):
        self.owner = None
        self.photo_point = None

    def reset_hands(self):
        self.tracker = HandTracker()
        self.hands.clear()
        self.fist_hand = None
        self.palm_id = None
        self.palm_anchor = None
        self.release_photo()

    def rotate_with_palm(self):
        """Track the center of one open palm in mirror-view coordinates."""
        ident = self.palm_id
        hand = self.hands.get(ident)
        if hand is None or hand.state != "open":
            self.palm_id = next((i for i,h in self.hands.items() if h.state == "open"),None)
            self.palm_anchor = None
            hand = self.hands.get(self.palm_id)
        if hand is None or hand.pose != "open":
            self.palm_anchor = None
            return
        joints = (0,5,9,13,17)
        center = (1-sum(hand.points[i][0] for i in joints)/5,
                  sum(hand.points[i][1] for i in joints)/5)
        if self.palm_anchor is not None:
            dx,dy = (center[axis]-self.palm_anchor[axis] for axis in (0,1))
            motion = math.hypot(dx,dy)
            if motion < .004:
                return
            if motion < .23:
                self.orbit_target -= 8.4*dx
                self.pitch_target = clamp(self.pitch_target+4.0*dy,-.34,.34)
        self.palm_anchor = center

    def update_hands(self, landmarks, size, ornaments):
        hands = self.tracker.update(landmarks,self.scene == "heart" or self.tree_counting)
        tracked_ids = {hand.identity for hand in self.tracker.hands}
        if self.fist_hand not in tracked_ids:
            self.fist_hand = None
        commands = set()
        current = {}
        for item in hands:
            x,y = item["pointer"]
            point = (size[0]*clamp(.5+(.5-x)*1.47,.015,.985),
                     size[1]*clamp(.5+(y-.5)*1.44,.015,.985))
            hand = self.hands.get(item["id"],HandCursor(point,point))
            hand.target = point
            hand.state = item["state"]
            hand.pose = item["pose"]
            hand.points = item["points"]
            if hand.state != "pinch":
                hand.picked = False
            current[item["id"]] = hand
            event = item["event"]
            if event and not self.handle_count_gesture(event,item["id"]):
                commands.add(event)
        self.hands = current
        self.rotate_with_palm()
        if self.scene == "tree" and not self.scattered["tree"] and "fist" not in commands:
            for identity, hand in self.hands.items():
                if hand.state != "pinch" or hand.picked:
                    continue
                hit = self.nearest(hand.target,ornaments,clamp(size[0]*.044,31,64))
                if hit != -1:
                    hand.picked = True
                    self.show_photo(hit,identity)
                    break
        if self.scene == "heart" or self.can_scatter:
            if "fist" in commands:
                self.scatter(False)
            elif "open" in commands:
                self.scatter(True)
        if self.owner is not None:
            hand = self.hands.get(self.owner)
            if hand is None or hand.state != "pinch":
                self.release_photo()


CHOOSER = """
set chosenFiles to choose file with prompt "选择照片挂件的图片" of type {"public.image"} with multiple selections allowed
set paths to {}
repeat with photoFile in chosenFiles
    set end of paths to POSIX path of photoFile
end repeat
set AppleScript's text item delimiters to linefeed
return paths as text
"""


class Desktop:
    def __init__(self, width, height, camera_index):
        pg.display.init()
        pg.font.init()
        pg.display.set_caption("冬日粒子 · Merry Christmas")
        pg.display.gl_set_attribute(pg.GL_CONTEXT_MAJOR_VERSION,4)
        pg.display.gl_set_attribute(pg.GL_CONTEXT_MINOR_VERSION,1)
        pg.display.gl_set_attribute(pg.GL_CONTEXT_PROFILE_MASK,pg.GL_CONTEXT_PROFILE_CORE)
        pg.display.gl_set_attribute(pg.GL_DOUBLEBUFFER,1)
        flags = pg.OPENGL | pg.DOUBLEBUF | pg.RESIZABLE
        pg.display.set_mode((width,height),flags,vsync=1)
        context = gl.create_context(require=330)
        self.context = context
        self.scene = SceneRenderer(context)
        self.overlay = Overlay(context)
        self.state = Show()
        self.camera = Camera(camera_index)
        self.photo_images = [None]*len(ORNAMENTS)
        self.notice = ""
        self.notice_until = 0
        self.file_picker = None
        self.drag = False

    def inform(self, message):
        self.notice, self.notice_until = message, self.state.time+4.0

    def load_photos(self, paths):
        if not paths:
            return
        first = self.state.photo if len(paths)==1 and self.state.photo >= 0 else 0
        loaded = 0
        for path in paths:
            try:
                picture = pg.image.load(path)
            except (OSError,pg.error):
                continue
            if max(picture.get_size()) > 1320:
                factor = 1320/max(picture.get_size())
                picture = pg.transform.smoothscale_by(picture,factor)
            self.photo_images[first+loaded] = Path(path).stem, picture
            loaded += 1
            if first+loaded >= len(self.photo_images):
                break
        self.inform(f"已替换 {loaded} 张挂件照片" if loaded else "无法读取所选图片。")

    def action(self, name):
        if name == "restart":
            self.state = Show()
            self.drag = False
            self.notice = ""
        elif name == "scatter":
            if self.state.can_scatter:
                self.state.scatter(not self.state.scattered[self.state.scene])
        elif name == "close_photo":
            self.state.close_photo()
        elif name == "camera":
            if self.camera.status == "off":
                self.camera.start()
            else:
                self.camera.close()
                self.state.reset_hands()
        elif name == "upload":
            if self.file_picker is None:
                self.file_picker = subprocess.Popen(
                    ["/usr/bin/osascript","-e",CHOOSER],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        elif name == "full":
            try:
                pg.display.toggle_fullscreen()
            except pg.error:
                self.inform("当前窗口无法切换全屏。")

    def events(self, size):
        keymap = {pg.K_SPACE:"scatter",pg.K_ESCAPE:"close_photo",
                  pg.K_f:"full",pg.K_c:"camera",pg.K_o:"upload",pg.K_r:"restart"}
        physical = pg.display.get_window_size()
        sx, sy = size[0]/max(1,physical[0]), size[1]/max(1,physical[1])
        for event in pg.event.get():
            if event.type == pg.QUIT:
                return False
            if event.type == pg.KEYDOWN and event.key in keymap:
                self.action(keymap[event.key])
            elif event.type == pg.MOUSEBUTTONDOWN and event.button == 1:
                point = event.pos[0]*sx,event.pos[1]*sy
                for action,rect in reversed(tuple(self.overlay.hits.items())):
                    if rect.collidepoint(point):
                        self.action(action)
                        break
                else:
                    index = self.state.nearest(point,self.scene.ornament_positions,23)
                    if index != -1:
                        self.state.show_photo(index)
                    else:
                        self.drag = True
            elif event.type == pg.MOUSEBUTTONUP and event.button == 1:
                self.drag = False
            elif event.type == pg.MOUSEMOTION and self.drag:
                angle = self.state.orbit_target+event.rel[0]*.008
                self.state.orbit_target = angle
            elif event.type == pg.DROPFILE and self.state.scene == "tree":
                self.load_photos([event.file])
        return True

    def run(self):
        clock = pg.time.Clock()
        try:
            while True:
                dt = min(.25,clock.tick(90)/1000)
                size = pg.display.get_window_size()
                if not self.events(size):
                    return
                if min(size) < 20:
                    continue
                state = self.state
                state.advance(dt)
                if self.file_picker and self.file_picker.poll() is not None:
                    selected, _ = self.file_picker.communicate()
                    self.file_picker = None
                    self.load_photos(selected.splitlines())
                hands, problem = self.camera.poll()
                if problem:
                    self.inform(problem)
                    state.reset_hands()
                if hands is not None:
                    state.update_hands(hands,size,self.scene.ornament_positions)
                target = self.context.screen
                self.scene.render(target,size,state)
                notice = self.notice if state.time < self.notice_until else ""
                self.overlay.render(size,state,pg.mouse.get_pos(),self.camera,
                                    list(state.hands.values()),self.scene.ornament_positions,notice,self.photo_images)
                pg.display.flip()
        finally:
            self.camera.close()
            if self.file_picker is not None:
                self.file_picker.terminate()
            pg.quit()


def snapshot(scene, width, height, filename):
    pg.font.init()
    context = gl.create_standalone_context(require=330)
    target = context.simple_framebuffer((width,height),components=4)
    state = Show(scene=scene,time=7.55 if scene=="tree" else 13.53)
    state.presence = {"tree":int(scene=="tree"),"heart":int(scene=="heart")}
    if scene == "heart":
        state.orbit = .15-HEART_ROTATION_SPEED*state.time
    render = SceneRenderer(context)
    render.render(target,(width,height),state)
    Overlay(context).render((width,height),state,(-20,-20),Camera(0),[],
                            render.ornament_positions,"",[None]*len(ORNAMENTS))
    pixels = target.read(components=3,alignment=1)
    image = pg.image.frombytes(pixels,(width,height),"RGB",flipped=True)
    pg.image.save(image,filename)


def main():
    parser = argparse.ArgumentParser(description="冬日粒子 · macOS 原生 OpenGL 窗口")
    parser.add_argument("--scene",choices=("tree","heart"),default="heart",help="仅用于离屏截图")
    parser.add_argument("--size",nargs=2,type=int,default=(1280,820),metavar=("宽","高"))
    parser.add_argument("--camera",type=int,default=0,help="Mac 上的摄像头编号，默认 0")
    parser.add_argument("--snapshot",type=Path,help="直接将当前场景渲染到图片")
    args = parser.parse_args()
    if min(args.size) < 420 or max(args.size) > 4096:
        parser.error("窗口尺寸应在 420 到 4096 之间。")
    try:
        if args.snapshot:
            snapshot(args.scene,*args.size,args.snapshot)
        else:
            Desktop(*args.size,args.camera).run()
    except (pg.error, gl.Error, OSError) as error:
        raise SystemExit(f"无法启动原生 OpenGL 场景：{error}") from error


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
