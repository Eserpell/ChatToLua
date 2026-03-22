-- ChatToLua script: demo_operation
-- Defined: 2026-03-18T22:03:14
-- Parameters: x (default: 0.3), y (default: 0.2), z (default: 0.1), iterations (default: 5.0), x_2 (default: 0.5)

function demo_operation(params)
    params = params or {}
    local x = params.x or 0.3
    local y = params.y or 0.2
    local z = params.z or 0.1
    local iterations = params.iterations or 5.0
    local x_2 = params.x_2 or 0.5

    robot.move_to_pose(table.unpack(folded))
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.standby()
    robot.gripper("open")
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.gripper("standby")
    for i = 1, 5 do
        robot.move_to_pose(table.unpack(home))
        repeat
            robot.end_step()
        until robot.get_state("target_position_reached") == 1.0
        robot.standby()
        robot.move_to_pose(table.unpack(ready_position))
        repeat
            robot.end_step()
        until robot.get_state("target_position_reached") == 1.0
        robot.standby()
    end
end
