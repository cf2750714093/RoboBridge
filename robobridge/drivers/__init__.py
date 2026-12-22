"""Register all built-in drivers into the central RoboBridge registry."""
from __future__ import annotations

from robobridge.core.registry import register_driver
from robobridge.drivers.custom_http import CustomHTTPDriver
from robobridge.drivers.mock_drivers import MockArmDriver, MockHumanoidDriver, MockQuadrupedDriver
from robobridge.drivers.ros2_universal import ROS2UniversalDriver
from robobridge.drivers.unitree_go2_webrtc import UnitreeGo2WebRTCDriver
from robobridge.drivers.unitree_sdk2 import UnitreeG1SDK2Driver, UnitreeGo2SDK2Driver


def register_builtin_drivers() -> None:
    register_driver("mock_quadruped", MockQuadrupedDriver)
    register_driver("mock_arm", MockArmDriver)
    register_driver("mock_humanoid", MockHumanoidDriver)
    register_driver("unitree_go2_webrtc", UnitreeGo2WebRTCDriver)
    register_driver("unitree_go2_sdk2", UnitreeGo2SDK2Driver)
    register_driver("unitree_g1_sdk2", UnitreeG1SDK2Driver)
    register_driver("ros2_universal", ROS2UniversalDriver)
    register_driver("custom_http", CustomHTTPDriver)
