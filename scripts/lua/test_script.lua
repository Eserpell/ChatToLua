-- ChatToLua script: test_script
-- Defined: 2026-03-17T22:46:03
-- Parameters: y (default: -0.2), dx (default: 0.1), joint_angle_1 (default: 0.872665)

function test_script(params)
    params = params or {}
    local y = params.y or -0.2
    local dx = params.dx or 0.1
    local joint_angle_1 = params.joint_angle_1 or 0.872665

    robot.move_to_pose(0.0, y, 0.0, 0.0, 0.0, 0.0)
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.standby()
    robot.gripper("open")
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.gripper("standby")
    robot.move_incrementally(dx, 0.0, 0.0, 0.0, 0.0, 0.0)
    repeat
        robot.end_step()
    until robot.get_joint_angle(1) >= joint_angle_1
    robot.standby()
end
