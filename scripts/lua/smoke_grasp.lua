-- ChatToLua script: smoke_grasp
-- Defined: 2026-03-21T21:08:45
-- Parameters: gripper_force (default: 10.0)

function smoke_grasp(params)
    params = params or {}
    local gripper_force = params.gripper_force or 10.0

    robot.move_incrementally(0.05, 0.0, 0.0, 0.0, 0.0, 0.0)
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.standby()
    robot.gripper("close")
    repeat
        robot.end_step()
    until robot.get_gripper_force() > gripper_force
    robot.gripper("standby")
end
